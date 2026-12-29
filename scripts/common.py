#!/usr/bin/env python3
"""Shared utilities for second-brain-mcp collection and sync scripts."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = REPO_ROOT / "01_raw"
CLEANED_DIR = REPO_ROOT / "02_cleaned"
MANIFEST_PATH = REPO_ROOT / "state" / "manifest.json"

DEFAULT_USER_AGENT = "second-brain-collector/1.0"
RAW_BACKLOG_THRESHOLD = int(os.environ.get("RAW_BACKLOG_THRESHOLD", "15"))


def load_dotenv(env_path: Path | None = None) -> None:
    path = env_path or (REPO_ROOT / ".env")
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def load_manifest() -> dict[str, Any]:
    if not MANIFEST_PATH.exists():
        return {"version": 1, "items": {}}
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    data.setdefault("version", 1)
    data.setdefault("items", {})
    return data


def save_manifest(manifest: dict[str, Any]) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(MANIFEST_PATH)


def sha256_short(text: str, length: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def slugify_filename(title: str, max_len: int = 48) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", title.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._ ")
    if not cleaned:
        return "untitled"
    return cleaned[:max_len].rstrip("._ ")


def yaml_quote(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def build_frontmatter(meta: dict[str, Any]) -> str:
    lines = ["---"]
    for k, v in meta.items():
        if v is None:
            continue
        if isinstance(v, (int, float, bool)):
            lines.append(f"{k}: {json.dumps(v)}")
        elif isinstance(v, list):
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        else:
            lines.append(f"{k}: {yaml_quote(str(v))}")
    lines.append("---")
    return "\n".join(lines)


class WorkerClient:
    """Thin client for Cloudflare Worker /inbox, /alerts, and /ingest endpoints."""

    def __init__(self, base_url: str | None = None, ingest_token: str | None = None):
        load_dotenv()
        self.base_url = (base_url or os.environ.get("WORKER_BASE_URL", "")).rstrip("/")
        self.token = ingest_token or os.environ.get("INGEST_TOKEN", "")

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.token and "your-subdomain" not in self.base_url)

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            raise RuntimeError("WORKER_BASE_URL or INGEST_TOKEN is not configured")
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Worker {method} {path} failed (HTTP {e.code}): {err_body}") from e

    def list_inbox(self) -> list[dict[str, Any]]:
        return self._request("GET", "/inbox").get("items", [])

    def delete_inbox(self, item_id: str) -> None:
        self._request("DELETE", f"/inbox/{urllib.parse.quote(item_id, safe='')}")

    def set_alert(
        self,
        alert_type: str,
        message: str,
        severity: str = "warning",
        meta: dict[str, Any] | None = None,
    ) -> None:
        if not self.enabled:
            print(f"[WARN] Worker unavailable; local alert [{alert_type}]: {message}")
            return
        self._request(
            "POST",
            "/alerts",
            {
                "type": alert_type,
                "severity": severity,
                "message": message,
                "meta": meta or {},
            },
        )

    def clear_alert(self, alert_type: str) -> None:
        if not self.enabled:
            return
        self._request("DELETE", f"/alerts/{urllib.parse.quote(alert_type, safe='')}")


def get_alert_client() -> Any:
    """Return WorkerClient in overseas mode, or ZillizDirectClient in CN / direct mode."""
    load_dotenv()
    mode = os.environ.get("DEPLOY_MODE", "").strip().lower()
    worker = WorkerClient()
    if mode != "cn" and worker.enabled:
        return worker
    try:
        from zilliz_direct import ZillizDirectClient

        direct = ZillizDirectClient()
        if direct.enabled:
            return direct
    except Exception:
        pass
    return worker


def sync_operational_alerts(manifest: dict[str, Any], worker: Any) -> None:
    """Update raw_backlog_high and need_local_pending alerts based on manifest state."""
    if not worker or not getattr(worker, "enabled", False):
        return
    items = manifest.get("items", {}).values()
    raw_count = sum(1 for it in items if it.get("status") == "raw")
    need_local_items = [it for it in items if it.get("status") == "need_local"]

    if raw_count >= RAW_BACKLOG_THRESHOLD:
        worker.set_alert(
            "raw_backlog_high",
            f"01_raw/ 目录已有 {raw_count} 篇待洗稿内容（阈值 {RAW_BACKLOG_THRESHOLD}），可在主力电脑上让本地 Agent 分批清洗入库。",
            severity="info",
            meta={"raw_count": raw_count},
        )
    else:
        worker.clear_alert("raw_backlog_high")

    if need_local_items:
        titles = [it.get("title") or it.get("url", "")[:60] for it in need_local_items[:5]]
        worker.set_alert(
            "need_local_pending",
            f"有 {len(need_local_items)} 条内容在云端触发反爬或抓取失败，请在主力电脑运行 python scripts/local_fallback.py 补录。示例：{'; '.join(titles)}",
            severity="warning",
            meta={"count": len(need_local_items)},
        )
    else:
        worker.clear_alert("need_local_pending")


def now_ts() -> int:
    return int(time.time())
