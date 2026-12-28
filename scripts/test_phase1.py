#!/usr/bin/env python3
"""End-to-end smoke test for Phase 1 deployed Cloudflare Worker + Zilliz Cloud.

Tests:
1. /health liveness & 401 auth guard
2. MCP initialize & tools/list
3. /ingest + MCP search_knowledge (Dense + BM25 hybrid search)
4. MCP save_memory + dedup guard + search_memory (dsh-fish-memory decay + reinforcement) + update_memory + delete_memory
5. /inbox new channel detection (xiaohongshu) -> [System Notice] in MCP response -> manage_alerts clear
6. Cleans up all temporary smoke-test data from Zilliz & KV.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def http_json(method: str, url: str, token: str | None = None, payload: dict | None = None) -> tuple[int, dict]:
    headers = {
        "Accept": "application/json",
        "User-Agent": "second-brain-mcp-client/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw}
        return e.code, parsed


def mcp_call(base_url: str, mcp_token: str, method: str, params: dict | None = None, req_id: int = 1) -> dict:
    payload: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    status, data = http_json("POST", f"{base_url}/mcp", token=mcp_token, payload=payload)
    assert status == 200, f"MCP {method} expected HTTP 200, got {status}: {data}"
    assert "error" not in data, f"MCP {method} returned RPC error: {data}"
    return data["result"]


def zilliz_delete_ids(collection: str, ids: list[str]) -> None:
    ep = os.environ.get("ZILLIZ_ENDPOINT", "").rstrip("/")
    tok = os.environ.get("ZILLIZ_TOKEN", "")
    if not ep or not tok or not ids:
        return
    quoted = ", ".join(json.dumps(i) for i in ids)
    http_json(
        "POST",
        f"{ep}/v2/vectordb/entities/delete",
        token=tok,
        payload={"collectionName": collection, "filter": f"id in [{quoted}]"},
    )


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    load_dotenv(repo_root / ".env")

    base_url = os.environ.get("WORKER_BASE_URL", "").rstrip("/")
    mcp_token = os.environ.get("MCP_TOKEN", "")
    ingest_token = os.environ.get("INGEST_TOKEN", "")

    if not base_url or "your-subdomain" in base_url:
        print("ERROR: WORKER_BASE_URL not configured in .env", file=sys.stderr)
        return 1

    created_kb_ids: list[str] = []
    created_mem_ids: list[str] = []
    created_inbox_ids: list[str] = []

    try:
        print("1) Checking /health and 401 auth guard ...")
        st, body = http_json("GET", f"{base_url}/health")
        assert st == 200 and body.get("ok") is True, f"/health failed: {st} {body}"

        st_unauth, _ = http_json("POST", f"{base_url}/mcp", payload={"jsonrpc": "2.0", "id": 1, "method": "ping"})
        assert st_unauth == 401, f"Expected 401 without token, got {st_unauth}"
        print("   [PASS] /health=200, unauthorized /mcp=401")

        print("2) Checking MCP initialize & tools/list ...")
        init_res = mcp_call(
            base_url,
            mcp_token,
            "initialize",
            {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1.0"}},
            req_id=1,
        )
        assert init_res["serverInfo"]["name"] == "second-brain-mcp"
        tools_res = mcp_call(base_url, mcp_token, "tools/list", {}, req_id=2)
        tool_names = [t["name"] for t in tools_res["tools"]]
        expected_tools = {
            "search_knowledge",
            "save_knowledge",
            "search_memory",
            "save_memory",
            "update_memory",
            "delete_memory",
            "manage_alerts",
        }
        assert expected_tools.issubset(set(tool_names)), f"Missing tools: {expected_tools - set(tool_names)}"
        print(f"   [PASS] MCP initialized, {len(tool_names)} tools registered: {', '.join(tool_names)}")

        print("3) Testing /ingest + hybrid search_knowledge (Dense + BM25) ...")
        st, ing_res = http_json(
            "POST",
            f"{base_url}/ingest",
            token=ingest_token,
            payload={
                "chunks": [
                    {
                        "doc_id": "__smoke_bili_test__",
                        "chunk_index": 0,
                        "source_type": "bilibili",
                        "chunk_type": "detail",
                        "title": "混合检索架构深度解析（烟雾测试）",
                        "author": "测试UP主",
                        "source_url": "https://www.bilibili.com/video/BV1smokeTest?t=125",
                        "tags": ["RAG", "BM25", "Zilliz"],
                        "content": "在中文技术文档检索中，将 bge-m3 稠密向量与 BM25 全文稀疏向量通过 RRF 融合排序，可以显著提升专有名词与精确报错码的召回准确率。",
                    }
                ]
            },
        )
        assert st == 200 and ing_res.get("ok"), f"/ingest failed: {st} {ing_res}"
        created_kb_ids.extend(ing_res.get("ids", []))
        time.sleep(2)  # allow Zilliz Serverless indexing visibility

        kb_res = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {
                "name": "search_knowledge",
                "arguments": {
                    "query": "BM25 RRF 融合排序 中文检索",
                    "source_type": "bilibili",
                    "top_k": 3,
                },
            },
            req_id=3,
        )
        kb_text = kb_res["content"][0]["text"]
        assert "BV1smokeTest?t=125" in kb_text, f"Expected Bili timestamp link in search_knowledge output: {kb_text}"
        print("   [PASS] /ingest + hybrid search_knowledge returned exact Bilibili timestamp link")

        print("4) Testing ai_memory lifecycle (save -> dedup -> decay search -> update -> archive) ...")
        m1 = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {
                "name": "save_memory",
                "arguments": {
                    "content": "用户烟雾测试偏好：平时使用 Android 手机，偶尔在 轻薄笔记本 上使用远程 MCP。",
                    "category": "profile",
                    "scope": "global",
                    "importance": 0.9,
                    "source_client": "smoke-test",
                },
            },
            req_id=4,
        )
        m1_text = m1["content"][0]["text"]
        match = re.search(r"id=([0-9a-f-]+)", m1_text)
        assert match, f"Could not extract memory id from: {m1_text}"
        mem_id = match.group(1)
        created_mem_ids.append(mem_id)
        time.sleep(2)

        # Dedup test
        m_dup = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {
                "name": "save_memory",
                "arguments": {
                    "content": "用户烟雾测试偏好：平时使用 Android 手机，偶尔在 轻薄笔记本 上使用远程 MCP。",
                    "category": "profile",
                },
            },
            req_id=5,
        )
        assert "跳过重复写入" in m_dup["content"][0]["text"], f"Dedup guard did not trigger: {m_dup}"

        # Decay search test
        ms = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {
                "name": "search_memory",
                "arguments": {"query": "用户的手机和便携电脑设备", "top_k": 3},
            },
            req_id=6,
        )
        ms_text = ms["content"][0]["text"]
        assert mem_id in ms_text and "halfLife=" in ms_text, f"Expected decay metrics & mem_id in output: {ms_text}"

        # Update & soft-delete test
        mu = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {
                "name": "update_memory",
                "arguments": {
                    "memory_id": mem_id,
                    "new_content": "用户烟雾测试偏好（已更新）：Android 手机 + 轻薄笔记本。",
                },
            },
            req_id=7,
        )
        assert "记忆已更新" in mu["content"][0]["text"], f"update_memory failed: {mu}"

        md = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {"name": "delete_memory", "arguments": {"memory_id": mem_id}},
            req_id=8,
        )
        assert "软归档" in md["content"][0]["text"], f"delete_memory failed: {md}"
        print("   [PASS] save_memory, dedup (>0.90), dsh-fish-memory decay search, update & soft-archive all passed")

        print("5) Testing /inbox new channel alert -> MCP [System Notice] -> manage_alerts clear ...")
        smoke_xhs_url = f"https://www.xiaohongshu.com/explore/smoke_{int(time.time())}?utm_source=test"
        st, inb_res = http_json(
            "POST",
            f"{base_url}/inbox",
            token=ingest_token,
            payload={"url": smoke_xhs_url},
        )
        assert st == 200 and inb_res.get("new_channel_alerted") is True, f"/inbox failed: {st} {inb_res}"
        created_inbox_ids.append(inb_res["item"]["id"])
        # Also verify dedup on same URL with different tracking param
        st2, inb_dup = http_json(
            "POST",
            f"{base_url}/inbox",
            token=ingest_token,
            payload={"url": smoke_xhs_url.replace("utm_source=test", "utm_campaign=dup")},
        )
        assert st2 == 200 and inb_dup.get("deduplicated") is True, f"/inbox dedup failed: {st2} {inb_dup}"

        notice_check = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {"name": "search_memory", "arguments": {"query": "系统测试查询"}},
            req_id=9,
        )
        notice_text = notice_check["content"][0]["text"]
        assert "[System Notice" in notice_text and "new_channel_detected" in notice_text, (
            f"Expected [System Notice] with new_channel_detected in output: {notice_text}"
        )

        clr = mcp_call(
            base_url,
            mcp_token,
            "tools/call",
            {"name": "manage_alerts", "arguments": {"action": "clear", "alert_type": "new_channel_detected"}},
            req_id=10,
        )
        assert "已清除系统告警" in clr["content"][0]["text"]
        print("   [PASS] /inbox unknown channel -> MCP [System Notice] -> clear alert verified")

        print("\nALL PHASE 1 END-TO-END TESTS PASSED!")
        return 0
    finally:
        print("6) Cleaning up temporary smoke-test data ...")
        zilliz_delete_ids("personal_knowledge", created_kb_ids)
        zilliz_delete_ids("ai_memory", created_mem_ids)
        for iid in created_inbox_ids:
            http_json("DELETE", f"{base_url}/inbox/{iid}", token=ingest_token)
        print("   [DONE] Cleanup complete.")


if __name__ == "__main__":
    raise SystemExit(main())
