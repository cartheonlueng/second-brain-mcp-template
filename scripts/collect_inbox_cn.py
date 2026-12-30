#!/usr/bin/env python3
"""China-domestic (CN) mobile inbox collector — zero proxy, zero ICP filing.

Supports two Mainland China direct channels:
1. [Primary / Recommended] Tencent Cloud CNB Private Repository Issues (api.cnb.cool)
   - Reuses the same CNB repo used for private Git storage & daily CI.
   - Fine-grained Access Token scoped only to repo issues, zero 200/month cap.
2. [Optional / Advanced] Feishu Bitable (open.feishu.cn)
   - Mobile writes via Bitable Automation Webhook (free tier cap: 200 runs/month).
   - Collector reads/marks records via Feishu Self-Built App OpenAPI.

Also supports `--keepalive` to ping Zilliz Cloud China Free during daily CNB cron runs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from collect_inbox import process_single_wechat
from common import (
    get_alert_client,
    load_dotenv,
    load_manifest,
    now_ts,
    save_manifest,
    sha256_short,
    sync_operational_alerts,
)
from zilliz_direct import ZillizDirectClient

CNB_API_BASE = "https://api.cnb.cool"
FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
CN_USER_AGENT = "second-brain-cn-collector/1.0"

TRACKING_PARAMS = {
    "chksm",
    "scene",
    "subscene",
    "clicktime",
    "enterid",
    "sessionid",
    "ascene",
    "fasttmpl_type",
    "fasttmpl_fullversion",
    "fasttmpl_flag",
    "realreporttime",
    "poc_token",
    "spm_id_from",
    "vd_source",
    "share_source",
    "share_medium",
    "share_plat",
    "share_session_id",
    "share_tag",
    "share_times",
    "bbid",
    "ts",
    "from",
    "isappinstalled",
}


def extract_first_url(raw_text: str) -> str:
    m = re.search(r"https?://[^\s\"'<>]+", raw_text or "", flags=re.IGNORECASE)
    if not m:
        return ""
    return m.group(0).rstrip("),.;!?，。；！？）】」》")


def normalize_inbox_url(raw_url: str) -> tuple[str, str, str]:
    """Return (normalized_url, host, source_type)."""
    parsed = urllib.parse.urlparse(raw_url.strip())
    qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    cleaned_qs = sorted(
        (k, v)
        for k, v in qs
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    )
    normalized = urllib.parse.urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urllib.parse.urlencode(cleaned_qs),
            "",
        )
    )
    host = (parsed.hostname or "").lower()
    if host == "mp.weixin.qq.com":
        source_type = "wechat"
    elif host == "bilibili.com" or host.endswith(".bilibili.com") or host == "b23.tv":
        source_type = "bilibili"
    else:
        source_type = "unknown"
    return normalized, host, source_type


def _http_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> Any:
    req_headers = {
        "Accept": "application/json",
        "User-Agent": CN_USER_AGENT,
    }
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        req_headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url, data=data, method=method, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} on {method} {url}: {err_body[:300]}") from exc


# =====================================================================
# Channel 1: Tencent Cloud CNB Private Repo OpenAPI Issues (Recommended)
# =====================================================================

def is_cnb_inbox_issue(issue: dict[str, Any], accept_all: bool = False) -> bool:
    if accept_all:
        return True
    title = str(issue.get("title") or "").strip().lower()
    if "inbox" in title or "收件箱" in title or "知识库" in title:
        return True
    labels = issue.get("labels") or []
    for lb in labels:
        name = lb.get("name", "") if isinstance(lb, dict) else str(lb)
        if name.strip().lower() == "inbox":
            return True
    return False


class CnbIssueClient:
    """Client for CNB OpenAPI Issue endpoints (verified against api.cnb.cool/swagger.json)."""

    def __init__(self, repo_slug: str | None = None, token: str | None = None):
        self.repo_slug = (repo_slug or os.environ.get("CNB_REPO_SLUG") or "").strip().strip("/")
        self.token = (token or os.environ.get("CNB_TOKEN") or "").strip()

    @property
    def enabled(self) -> bool:
        return bool(
            self.repo_slug
            and self.token
            and not self.repo_slug.startswith("your-")
            and not self.token.startswith("your_")
        )

    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def list_open_issues(self, page_size: int = 50) -> list[dict[str, Any]]:
        qs = urllib.parse.urlencode({"state": "open", "page": 1, "page_size": page_size})
        url = f"{CNB_API_BASE}/{self.repo_slug}/-/issues?{qs}"
        data = _http_json("GET", url, headers=self._headers)
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("issues"), list):
            return data["issues"]
        return []

    def get_issue(self, number: str | int) -> dict[str, Any]:
        url = f"{CNB_API_BASE}/{self.repo_slug}/-/issues/{number}"
        data = _http_json("GET", url, headers=self._headers)
        return data if isinstance(data, dict) else {}

    def comment_issue(self, number: str | int, body: str) -> None:
        url = f"{CNB_API_BASE}/{self.repo_slug}/-/issues/{number}/comments"
        _http_json("POST", url, headers=self._headers, payload={"body": body})

    def close_issue(self, number: str | int) -> None:
        url = f"{CNB_API_BASE}/{self.repo_slug}/-/issues/{number}"
        _http_json(
            "PATCH",
            url,
            headers=self._headers,
            payload={"state": "closed", "state_reason": "completed"},
        )


# =====================================================================
# Channel 2: Feishu Bitable (Optional Advanced Channel)
# =====================================================================

def extract_feishu_field_text(val: Any) -> str:
    """Normalize Feishu Bitable field values (plain text, rich-text segments, or URL objects)."""
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        return str(val.get("link") or val.get("text") or "").strip()
    if isinstance(val, list):
        parts: list[str] = []
        for elem in val:
            if isinstance(elem, str):
                parts.append(elem)
            elif isinstance(elem, dict):
                parts.append(str(elem.get("link") or elem.get("text") or ""))
        return " ".join(p.strip() for p in parts if p and p.strip()).strip()
    return str(val).strip()


def pick_feishu_record_fields(fields: dict[str, Any]) -> tuple[str, str, str]:
    """Return (raw_text, status_value, status_column_name) from flexible Feishu column names."""
    raw_text = ""
    for key in ("raw_text", "url", "URL", "链接", "文章链接", "内容", "文本"):
        if key in fields:
            raw_text = extract_feishu_field_text(fields.get(key))
            if raw_text:
                break
    if not raw_text:
        for v in fields.values():
            cand = extract_feishu_field_text(v)
            if "http://" in cand or "https://" in cand:
                raw_text = cand
                break

    status_col = "status"
    status_val = ""
    for key in ("status", "Status", "状态"):
        if key in fields:
            status_col = key
            status_val = extract_feishu_field_text(fields.get(key)).lower()
            break
    return raw_text, status_val, status_col


class FeishuBitableClient:
    """Read & update Feishu Bitable inbox records using Self-Built App OpenAPI."""

    def __init__(self):
        self.app_id = os.environ.get("FEISHU_APP_ID", "").strip()
        self.app_secret = os.environ.get("FEISHU_APP_SECRET", "").strip()
        self.app_token = os.environ.get("FEISHU_BITABLE_APP_TOKEN", "").strip()
        self.table_id = os.environ.get("FEISHU_BITABLE_TABLE_ID", "").strip()
        self._tenant_token: str | None = None

    @property
    def enabled(self) -> bool:
        vals = (self.app_id, self.app_secret, self.app_token, self.table_id)
        return all(v and not v.startswith("your_") for v in vals)

    def _get_token(self) -> str:
        if self._tenant_token:
            return self._tenant_token
        res = _http_json(
            "POST",
            f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
            payload={"app_id": self.app_id, "app_secret": self.app_secret},
        )
        if res.get("code") != 0 or not res.get("tenant_access_token"):
            raise RuntimeError(f"Feishu tenant_access_token failed: {res}")
        self._tenant_token = str(res["tenant_access_token"])
        return self._tenant_token

    def list_pending_records(self) -> list[dict[str, Any]]:
        token = self._get_token()
        url = (
            f"{FEISHU_API_BASE}/bitable/v1/apps/{self.app_token}/tables/{self.table_id}/records"
            "?page_size=100"
        )
        res = _http_json("GET", url, headers={"Authorization": f"Bearer {token}"})
        if res.get("code") != 0:
            raise RuntimeError(f"Feishu bitable list records failed: {res}")
        items = ((res.get("data") or {}).get("items")) or []
        pending: list[dict[str, Any]] = []
        for rec in items:
            fields = rec.get("fields") or {}
            raw_text, status_val, status_col = pick_feishu_record_fields(fields)
            if not raw_text:
                continue
            if status_val in ("", "pending", "待处理", "待抓取"):
                pending.append(
                    {
                        "record_id": rec.get("record_id", ""),
                        "raw_text": raw_text,
                        "status_col": status_col,
                    }
                )
        return pending

    def update_record_status(self, record_id: str, status_col: str, status_value: str) -> None:
        token = self._get_token()
        url = (
            f"{FEISHU_API_BASE}/bitable/v1/apps/{self.app_token}/tables/{self.table_id}/records/{record_id}"
        )
        res = _http_json(
            "PUT",
            url,
            headers={"Authorization": f"Bearer {token}"},
            payload={"fields": {status_col: status_value}},
        )
        if res.get("code") != 0:
            raise RuntimeError(f"Feishu bitable update record failed: {res}")


# =====================================================================
# Unified Item Processing
# =====================================================================

def dispatch_inbox_url(
    raw_text: str,
    manifest: dict[str, Any],
    alert_client: Any,
    *,
    use_playwright: bool = True,
) -> tuple[str, str]:
    """Process one inbox text payload and return (outcome_status, summary_message)."""
    url = extract_first_url(raw_text)
    if not url:
        return "invalid_no_url", "未检测到有效 http(s) 链接，已忽略。"

    norm_url, host, source_type = normalize_inbox_url(url)
    note = raw_text.replace(url, "").strip() or None

    if source_type == "wechat":
        st, doc_id = process_single_wechat(
            norm_url,
            manifest,
            note=note,
            use_playwright=use_playwright,
        )
        if st == "saved":
            return "done", f"已抓取公众号文章并写入 01_raw/ ({doc_id})。"
        if st == "duplicate":
            return "duplicate", f"该公众号文章已在知识库中 ({doc_id})，自动跳过。"
        return "need_local", f"抓取触发反爬，已标记 need_local ({doc_id})，待本地补录。"

    if source_type == "bilibili":
        key = f"bili_url_{sha256_short(norm_url, 12)}"
        manifest["items"].setdefault(
            key,
            {
                "doc_id": key,
                "source_type": "bilibili",
                "url": norm_url,
                "note": note,
                "status": "pending_bili_url",
                "updated_at": now_ts(),
            },
        )
        return "queued_bili", f"已转交 B 站采集队列 ({key})。"

    # Unknown channel (e.g., Xiaohongshu / Zhihu) -> raise passive [System Notice]
    if alert_client and getattr(alert_client, "enabled", False):
        alert_client.set_alert(
            "new_channel_detected",
            f"收件箱检测到新渠道域名 ({host})，链接已记录。请确认是否接入该渠道解析规则，以及是否需要开启隐私分级策略。",
            severity="info",
            meta={"host": host, "sample_url": norm_url},
        )
    key = f"unknown_{sha256_short(norm_url, 12)}"
    manifest["items"].setdefault(
        key,
        {
            "doc_id": key,
            "source_type": "unknown",
            "host": host,
            "url": norm_url,
            "note": note,
            "status": "pending_new_channel",
            "updated_at": now_ts(),
        },
    )
    return "new_channel", f"检测到新渠道域名 ({host})，已触发系统提醒并暂存链接。"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect China-domestic mobile inbox (CNB Private Issues + optional Feishu Bitable)"
    )
    parser.add_argument("--no-playwright", action="store_true", help="Disable Playwright fallback for WeChat")
    parser.add_argument("--keepalive", action="store_true", help="Ping Zilliz Cloud China Free cluster to keep it active")
    args = parser.parse_args()

    load_dotenv()
    manifest = load_manifest()
    alert_client = get_alert_client()
    cnb = CnbIssueClient()
    feishu = FeishuBitableClient()
    accept_all_cnb = os.environ.get("CNB_INBOX_ACCEPT_ALL_OPEN", "").strip().lower() in ("1", "true", "yes")

    if args.keepalive:
        direct = ZillizDirectClient()
        if direct.enabled:
            try:
                cols = direct.ping()
                print(f"[KEEPALIVE] Zilliz Cloud China OK (collections={cols})")
                direct.clear_alert("zilliz_keepalive_failed")
            except Exception as exc:
                print(f"[KEEPALIVE WARN] Zilliz ping failed: {exc}", file=sys.stderr)
                direct.set_alert(
                    "zilliz_keepalive_failed",
                    f"每日 Zilliz 中国版保活检查失败：{exc}",
                    severity="error",
                )

    stats: dict[str, int] = {}
    channel_errors: list[str] = []

    try:
        # 1. Primary CN channel: CNB Private Repo Issues
        if cnb.enabled:
            try:
                issues = cnb.list_open_issues()
                matched = [it for it in issues if is_cnb_inbox_issue(it, accept_all=accept_all_cnb)]
                print(f"[CNB INBOX] Found {len(matched)} open inbox issue(s) out of {len(issues)} open issue(s)")
                for issue in matched:
                    num = issue.get("number")
                    title = str(issue.get("title") or "")
                    body = str(issue.get("body") or "")
                    if not body and num is not None:
                        try:
                            detail = cnb.get_issue(num)
                            body = str(detail.get("body") or "")
                        except Exception as exc:
                            print(f"  [WARN] Failed to fetch CNB issue #{num} detail: {exc}")
                    raw_text = f"{title}\n{body}".strip()
                    outcome, msg = dispatch_inbox_url(
                        raw_text,
                        manifest,
                        alert_client,
                        use_playwright=not args.no_playwright,
                    )
                    stats[f"cnb:{outcome}"] = stats.get(f"cnb:{outcome}", 0) + 1
                    print(f"  - CNB #{num} -> {outcome}: {msg}")
                    if num is not None:
                        try:
                            cnb.comment_issue(num, f"🤖 {msg}")
                        except Exception as exc:
                            print(f"    [WARN] Comment CNB #{num} failed: {exc}")
                        try:
                            cnb.close_issue(num)
                        except Exception as exc:
                            print(f"    [WARN] Close CNB #{num} failed: {exc}")
                    time.sleep(1.0)
            except Exception as exc:
                channel_errors.append(f"CNB Issues: {exc}")
                print(f"[ERROR] CNB Issues channel failed: {exc}", file=sys.stderr)
        else:
            print("[CNB INBOX] Skipped (CNB_REPO_SLUG / CNB_TOKEN not configured)")

        # 2. Optional Advanced CN channel: Feishu Bitable
        if feishu.enabled:
            try:
                records = feishu.list_pending_records()
                print(f"[FEISHU INBOX] Found {len(records)} pending Bitable record(s)")
                for rec in records:
                    rid = rec["record_id"]
                    outcome, msg = dispatch_inbox_url(
                        rec["raw_text"],
                        manifest,
                        alert_client,
                        use_playwright=not args.no_playwright,
                    )
                    stats[f"feishu:{outcome}"] = stats.get(f"feishu:{outcome}", 0) + 1
                    print(f"  - Feishu {rid} -> {outcome}: {msg}")
                    if rid:
                        try:
                            feishu.update_record_status(rid, rec["status_col"], outcome)
                        except Exception as exc:
                            print(f"    [WARN] Update Feishu record {rid} failed: {exc}")
                    time.sleep(1.0)
            except Exception as exc:
                channel_errors.append(f"Feishu Bitable: {exc}")
                print(f"[ERROR] Feishu Bitable channel failed: {exc}", file=sys.stderr)
        else:
            print("[FEISHU INBOX] Skipped (optional Feishu Bitable credentials not configured)")
    finally:
        save_manifest(manifest)
        sync_operational_alerts(manifest, alert_client)

    print(f"[CN INBOX DONE] stats={stats}, errors={len(channel_errors)}")
    return 1 if channel_errors and not stats else 0


if __name__ == "__main__":
    raise SystemExit(main())
