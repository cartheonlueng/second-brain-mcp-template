#!/usr/bin/env python3
"""Phase 5 End-to-End Alert Drill, Multi-Client Memory Test, and Full Repo Security Audit.

Tests:
1. Drill 1: bili_cookie_expired -> surfaced in MCP search_memory [System Notice] -> cleared via manage_alerts.
2. Drill 2: new_channel_detected (Xiaohongshu URL via /inbox) -> surfaced in MCP search_knowledge -> cleared & inbox cleaned.
3. Drill 3: raw_backlog_high + need_local_pending simultaneously -> both surfaced in [System Notice] -> both cleared.
4. Drill 4: Cross-client memory sync (save from laptop-client -> recall with dsh-fish-memory decay -> archive & hard-delete smoke row).
5. Security Audit: Verify .env untracked, zero audio binaries in git, zero real secret values leaked across all git-tracked files.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from common import REPO_ROOT, WorkerClient, load_dotenv


def mcp_tool(base_url: str, mcp_token: str, name: str, arguments: dict) -> str:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    req = urllib.request.Request(
        f"{base_url}/mcp",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {mcp_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "second-brain-phase5-drill/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    assert "error" not in data, f"MCP tool {name} returned error: {data}"
    return data["result"]["content"][0]["text"]


def zilliz_delete_memory(mem_id: str) -> None:
    ep = os.environ.get("ZILLIZ_ENDPOINT", "").rstrip("/")
    tok = os.environ.get("ZILLIZ_TOKEN", "")
    if not ep or not tok or not mem_id:
        return
    req = urllib.request.Request(
        f"{ep}/v2/vectordb/entities/delete",
        data=json.dumps({"collectionName": "ai_memory", "filter": f'id in ["{mem_id}"]'}).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": f"Bearer {tok}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def run_security_audit() -> None:
    print("5) Running full Git repository security audit ...")
    # 5a. Ensure .env is not tracked
    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=str(REPO_ROOT), text=True, encoding="utf-8"
    ).splitlines()
    assert ".env" not in tracked, "CRITICAL: .env is tracked by Git!"

    # 5b. Ensure zero audio/video binaries are tracked
    bad_exts = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".mp4", ".mkv", ".webm"}
    media_files = [f for f in tracked if Path(f).suffix.lower() in bad_exts]
    assert not media_files, f"CRITICAL: Media files tracked by Git: {media_files}"

    # 5c. Scan all tracked files for any actual secret values from local .env
    secret_keys = [
        "ZILLIZ_TOKEN",
        "MCP_TOKEN",
        "INGEST_TOKEN",
        "BILI_SESSDATA",
        "SILICONFLOW_API_KEY",
        "DEEPSEEK_API_KEY",
    ]
    secrets_to_check: list[tuple[str, str]] = []
    for k in secret_keys:
        v = os.environ.get(k, "").strip()
        if len(v) >= 12 and not v.startswith("your_"):
            secrets_to_check.append((k, v))

    leaks: list[str] = []
    for rel in tracked:
        fp = REPO_ROOT / rel
        if not fp.is_file():
            continue
        try:
            content = fp.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for k, v in secrets_to_check:
            if v in content:
                leaks.append(f"{rel} contains {k}")

    assert not leaks, f"CRITICAL: Secret leaks detected in tracked files: {leaks}"
    print(
        f"   [PASS] Audited {len(tracked)} tracked files against {len(secrets_to_check)} active secrets: "
        "0 secret leaks, 0 audio binaries, .env untracked."
    )


def main() -> int:
    load_dotenv()
    base_url = os.environ["WORKER_BASE_URL"].rstrip("/")
    mcp_token = os.environ["MCP_TOKEN"]
    worker = WorkerClient()

    created_inbox_ids: list[str] = []
    created_mem_id: str | None = None

    try:
        # Drill 1: bili_cookie_expired
        print("1) Alert Drill 1: bili_cookie_expired -> MCP [System Notice] -> clear ...")
        worker.set_alert(
            "bili_cookie_expired",
            "B 站 SESSDATA Cookie 已过期，请更新本地 .env 与 GitHub ACTIONS_SECRETS。",
            severity="warning",
        )
        out1 = mcp_tool(base_url, mcp_token, "search_memory", {"query": "用户设备信息", "top_k": 2})
        assert "[System Notice" in out1 and "bili_cookie_expired" in out1, f"Alert 1 not surfaced:\n{out1}"
        clr1 = mcp_tool(base_url, mcp_token, "manage_alerts", {"action": "clear", "alert_type": "bili_cookie_expired"})
        assert "已清除系统告警" in clr1
        print("   [PASS] bili_cookie_expired surfaced & cleared via MCP")

        # Drill 2: new_channel_detected (Xiaohongshu privacy reminder)
        print("2) Alert Drill 2: Xiaohongshu /inbox -> new_channel_detected -> MCP [System Notice] -> clear ...")
        xhs_url = f"https://www.xiaohongshu.com/explore/phase5_drill_{int(time.time())}"
        inb = worker._request("POST", "/inbox", {"url": xhs_url})
        assert inb.get("ok") and inb.get("new_channel_alerted") is True, f"Expected new channel alert: {inb}"
        created_inbox_ids.append(inb["item"]["id"])

        out2 = mcp_tool(base_url, mcp_token, "search_knowledge", {"query": "个人知识库混合检索", "top_k": 2})
        assert "[System Notice" in out2 and "new_channel_detected" in out2 and "xiaohongshu.com" in out2, (
            f"Alert 2 not surfaced:\n{out2}"
        )
        clr2 = mcp_tool(base_url, mcp_token, "manage_alerts", {"action": "clear", "alert_type": "new_channel_detected"})
        assert "已清除系统告警" in clr2
        print("   [PASS] Xiaohongshu new_channel_detected surfaced & cleared via MCP")

        # Drill 3: raw_backlog_high + need_local_pending concurrently
        print("3) Alert Drill 3: raw_backlog_high + need_local_pending concurrent notice ...")
        worker.set_alert("raw_backlog_high", "01_raw/ 目录已有 18 篇待洗稿内容（演练）。", severity="info")
        worker.set_alert("need_local_pending", "有 2 条内容触发反爬待主力机补录（演练）。", severity="warning")
        out3 = mcp_tool(base_url, mcp_token, "search_memory", {"query": "设备", "top_k": 2})
        assert "raw_backlog_high" in out3 and "need_local_pending" in out3, f"Concurrent alerts missing:\n{out3}"
        mcp_tool(base_url, mcp_token, "manage_alerts", {"action": "clear", "alert_type": "raw_backlog_high"})
        mcp_tool(base_url, mcp_token, "manage_alerts", {"action": "clear", "alert_type": "need_local_pending"})
        verify_empty = mcp_tool(base_url, mcp_token, "manage_alerts", {"action": "list"})
        assert "没有任何待处理的系统告警" in verify_empty, f"Expected empty alerts, got: {verify_empty}"
        print("   [PASS] raw_backlog_high + need_local_pending both surfaced & cleared cleanly")

        # Drill 4: Cross-client memory persistence (laptop-client -> weekday-pc recall)
        print("4) Cross-device Drill: save_memory (source_client=laptop-client) -> search_memory -> archive ...")
        saved = mcp_tool(
            base_url,
            mcp_token,
            "save_memory",
            {
                "content": "Phase 5 跨设备联调演练：轻薄笔记本 仅挂载 Remote MCP，零本地依赖即可共享云端记忆。",
                "category": "temp",
                "scope": "project:second-brain-drill",
                "importance": 0.4,
                "source_client": "laptop-client",
            },
        )
        m = re.search(r"id=([0-9a-f-]+)", saved)
        assert m, f"Missing memory id in save_memory response: {saved}"
        created_mem_id = m.group(1)
        time.sleep(2)

        recalled = mcp_tool(
            base_url,
            mcp_token,
            "search_memory",
            {"query": "轻薄笔记本 跨设备联调演练", "scope": "project:second-brain-drill", "top_k": 3},
        )
        assert created_mem_id in recalled and "halfLife=" in recalled, f"Cross-device recall failed:\n{recalled}"
        # temp category (mult=0.25, imp=0.4 -> H = 30 * 1.8 * 0.25 = 13.5 -> 14d)
        assert "halfLife=14d" in recalled or "halfLife=13d" in recalled, f"Unexpected temp halfLife:\n{recalled}"
        mcp_tool(base_url, mcp_token, "delete_memory", {"memory_id": created_mem_id})
        print("   [PASS] Cross-device memory saved, recalled with 14d temp half-life, and archived")

        # Drill 5: Full repository security audit
        run_security_audit()

        print("\nALL PHASE 5 DRILLS & SECURITY AUDIT PASSED!")
        return 0
    finally:
        for iid in created_inbox_ids:
            try:
                worker.delete_inbox(iid)
            except Exception:
                pass
        if created_mem_id:
            try:
                zilliz_delete_memory(created_mem_id)
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
