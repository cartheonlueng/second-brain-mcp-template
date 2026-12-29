#!/usr/bin/env python3
"""Offline unit & stdio integration tests for the China-domestic (CN) mode.

Runs cleanly WITHOUT any real cloud credentials by default.
Pass `--live` if you have configured ZILLIZ_ENDPOINT / ZILLIZ_TOKEN / SILICONFLOW_API_KEY
in .env and want to run a live round-trip smoke test.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from collect_inbox_cn import (  # noqa: E402
    dispatch_inbox_url,
    is_cnb_inbox_issue,
    normalize_inbox_url,
    pick_feishu_record_fields,
)
from mcp_local.server import process_rpc_message  # noqa: E402
from zilliz_direct import (  # noqa: E402
    ZillizDirectClient,
    apply_doc_diversity_cap,
    compute_half_life_days,
    score_and_rank_memories,
)


class _FakeEmbedder:
    enabled = True
    model = "BAAI/bge-m3"

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            vec = [0.0] * 1024
            vec[0] = 1.0 if "记忆" in t or "偏好" in t else 0.5
            vec[1] = 1.0 if "知识" in t or "RAG" in t else 0.5
            out.append(vec)
        return out


class _FakeZillizClient(ZillizDirectClient):
    """In-memory mock matching ZillizDirectClient's interface for offline tests."""

    def __init__(self) -> None:
        self.endpoint = "https://mock.zilliz.com.cn"
        self.token = "mock-token"
        self.embedder = _FakeEmbedder()  # type: ignore[assignment]
        self.kb: list[dict[str, Any]] = []
        self.mem: dict[str, dict[str, Any]] = {}
        self.alerts: dict[str, dict[str, Any]] = {}

    @property
    def enabled(self) -> bool:
        return True

    def upsert_knowledge_chunks(self, chunks: list[dict[str, Any]]) -> dict[str, Any]:
        ids = []
        for i, c in enumerate(chunks):
            cid = c.get("id") or f"{c['doc_id']}#{c.get('chunk_index', i)}"
            row = dict(c)
            row["id"] = cid
            self.kb.append(row)
            ids.append(cid)
        return {"ok": True, "upsertCount": len(ids), "ids": ids}

    def hybrid_search_knowledge(
        self,
        query: str,
        source_type: str | None = None,
        author: str | None = None,
        chunk_type: str | None = None,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        rows = [
            r
            for r in self.kb
            if (not source_type or r.get("source_type") == source_type)
            and (not author or r.get("author") == author)
            and (not chunk_type or r.get("chunk_type") == chunk_type)
        ]
        return apply_doc_diversity_cap(rows, top_k, max_per_doc=2)

    def upsert_memory_records(self, records: list[dict[str, Any]]) -> None:
        for r in records:
            self.mem[r["id"]] = dict(r)

    def search_memories_raw(
        self,
        query_vector: list[float],
        category: str | None = None,
        scope: str | None = None,
        include_archived: bool = False,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        out = []
        for r in self.mem.values():
            if not include_archived and r.get("status") != "active":
                continue
            if category and r.get("category") != category:
                continue
            if scope and r.get("scope") != scope:
                continue
            cp = dict(r)
            cp["distance"] = 0.95 if query_vector[0] == r["dense_vector"][0] else 0.72
            out.append(cp)
        return out[:limit]

    def get_memory_by_id(self, memory_id: str) -> dict[str, Any] | None:
        r = self.mem.get(memory_id)
        return dict(r) if r else None

    def set_alert(
        self,
        alert_type: str,
        message: str,
        severity: str = "warning",
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.alerts[alert_type] = {
            "type": alert_type,
            "severity": severity,
            "message": message,
            "updated_at": int(time.time()),
            "meta": meta or {},
        }

    def clear_alert(self, alert_type: str) -> None:
        self.alerts.pop(alert_type, None)

    def list_alerts(self) -> list[dict[str, Any]]:
        return sorted(self.alerts.values(), key=lambda x: x["updated_at"], reverse=True)


def test_decay_and_diversity() -> None:
    print("1) Testing dsh-fish-memory half-life decay & per-doc diversity cap ...")
    hl_profile = compute_half_life_days(0.9, "profile")
    hl_temp = compute_half_life_days(0.4, "temp")
    assert round(hl_profile) == 504, f"Expected ~504d profile half-life, got {hl_profile}"
    assert round(hl_temp) in (13, 14), f"Expected ~14d temp half-life, got {hl_temp}"

    now_sec = 1800000000
    ranked = score_and_rank_memories(
        [
            {
                "id": "old_temp",
                "category": "temp",
                "importance": 0.3,
                "activation": 1.0,
                "last_accessed_at": now_sec - 60 * 86400,
                "distance": 0.85,
            },
            {
                "id": "fresh_pref",
                "category": "preference",
                "importance": 0.9,
                "activation": 1.2,
                "last_accessed_at": now_sec - 5 * 86400,
                "distance": 0.82,
            },
        ],
        now_sec=now_sec,
        top_k=2,
    )
    assert ranked[0]["record"]["id"] == "fresh_pref", f"Decay rerank failed: {ranked}"

    diverse = apply_doc_diversity_cap(
        [
            {"id": "a#0", "doc_id": "doc_a"},
            {"id": "a#1", "doc_id": "doc_a"},
            {"id": "a#2", "doc_id": "doc_a"},
            {"id": "b#0", "doc_id": "doc_b"},
        ],
        limit=3,
        max_per_doc=2,
    )
    assert [x["id"] for x in diverse] == ["a#0", "a#1", "b#0"], f"Diversity cap failed: {diverse}"
    print("   [PASS] Half-life math and diversity cap verified")


def test_mcp_rpc_and_tools() -> None:
    print("2) Testing all 7 local MCP tools + dedup + [System Notice] ...")
    fake = _FakeZillizClient()

    # initialize & tools/list
    init_r = process_rpc_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        fake,
        async_reinforce=False,
    )
    assert init_r and init_r["result"]["serverInfo"]["name"] == "second-brain-mcp-cn"

    list_r = process_rpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, fake)
    assert list_r and len(list_r["result"]["tools"]) == 7

    # save_knowledge + search_knowledge
    sk = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "save_knowledge",
                "arguments": {
                    "title": "RAG 中文混合检索笔记",
                    "content": "Dense + jieba BM25 + RRF 融合排序效果极佳。",
                    "source_type": "note",
                    "tags": ["RAG", "Zilliz"],
                },
            },
        },
        fake,
        async_reinforce=False,
    )
    assert sk and "已写入个人知识库" in sk["result"]["content"][0]["text"]

    # Raise alert -> verify [System Notice] surfaces on search_knowledge
    fake.set_alert("bili_cookie_expired", "B 站 SESSDATA 已过期（演练）")
    sr = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "search_knowledge", "arguments": {"query": "RAG"}},
        },
        fake,
        async_reinforce=False,
    )
    sr_text = sr["result"]["content"][0]["text"]  # type: ignore[index]
    assert "RAG 中文混合检索笔记" in sr_text and "[System Notice" in sr_text and "bili_cookie_expired" in sr_text

    # Clear alert via manage_alerts
    clr = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "manage_alerts", "arguments": {"action": "clear", "alert_type": "bili_cookie_expired"}},
        },
        fake,
        async_reinforce=False,
    )
    assert clr and "已清除系统告警" in clr["result"]["content"][0]["text"]

    # save_memory -> dedup -> search_memory -> update_memory -> delete_memory
    m1 = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "save_memory",
                "arguments": {"content": "用户偏好：纯境内免代理环境使用 Python 与 Zilliz 中国版。", "category": "preference"},
            },
        },
        fake,
        async_reinforce=False,
    )
    m1_text = m1["result"]["content"][0]["text"]  # type: ignore[index]
    assert "长期记忆已保存：id=" in m1_text
    mem_id = m1_text.split("id=")[1].split(" ")[0]

    m_dup = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {
                "name": "save_memory",
                "arguments": {"content": "用户偏好：纯境内免代理环境使用 Python 与 Zilliz 中国版。"},
            },
        },
        fake,
        async_reinforce=False,
    )
    assert m_dup and "跳过重复写入" in m_dup["result"]["content"][0]["text"]

    ms = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {"name": "search_memory", "arguments": {"query": "用户偏好记忆"}},
        },
        fake,
        async_reinforce=False,
    )
    assert ms and mem_id in ms["result"]["content"][0]["text"] and "halfLife=" in ms["result"]["content"][0]["text"]

    mu = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "update_memory",
                "arguments": {"memory_id": mem_id, "new_content": "用户偏好（已更新）：境内免代理双轨方案。"},
            },
        },
        fake,
        async_reinforce=False,
    )
    assert mu and "记忆已更新" in mu["result"]["content"][0]["text"]

    md = process_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "delete_memory", "arguments": {"memory_id": mem_id}},
        },
        fake,
        async_reinforce=False,
    )
    assert md and "软归档" in md["result"]["content"][0]["text"]
    assert fake.mem[mem_id]["status"] == "archived"
    print("   [PASS] All 7 MCP tools, dedup, updates, soft-delete, and [System Notice] verified")


def test_stdio_subprocess() -> None:
    print("3) Testing real stdio subprocess JSON-RPC transport (mcp_local/server.py) ...")
    proc = subprocess.Popen(
        [sys.executable, "-u", str(REPO_ROOT / "mcp_local" / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
    )
    assert proc.stdin and proc.stdout
    try:
        for req in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        ]:
            proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        proc.stdin.close()

        lines = [ln.strip() for ln in proc.stdout.readlines() if ln.strip()]
        assert len(lines) == 3, f"Expected 3 JSON-RPC responses (notification skipped), got {len(lines)}: {lines}"
        r1, r2, r3 = (json.loads(ln) for ln in lines)
        assert r1["id"] == 1 and r1["result"]["serverInfo"]["name"] == "second-brain-mcp-cn"
        assert r2["id"] == 2 and r2["result"] == {}
        assert r3["id"] == 3 and len(r3["result"]["tools"]) == 7
        print("   [PASS] Real stdio JSON-RPC framing & notification handling OK")
    finally:
        proc.wait(timeout=5)


def test_cn_inbox_parsers() -> None:
    print("4) Testing CNB Issue matcher, Feishu Bitable field parser & URL router ...")
    assert is_cnb_inbox_issue({"title": "inbox", "labels": []})
    assert is_cnb_inbox_issue({"title": "随手存一篇", "labels": [{"name": "inbox"}]})
    assert not is_cnb_inbox_issue({"title": "fix: bug in parser", "labels": [{"name": "bug"}]})

    raw_text, st, col = pick_feishu_record_fields(
        {
            "raw_text": [{"type": "text", "text": "好文推荐 https://mp.weixin.qq.com/s/demo?utm_source=wx"}],
            "状态": "pending",
        }
    )
    assert "mp.weixin.qq.com/s/demo" in raw_text and st == "pending" and col == "状态"

    norm, host, stype = normalize_inbox_url("https://mp.weixin.qq.com/s/abc?chksm=123&utm_source=app#top")
    assert norm == "https://mp.weixin.qq.com/s/abc" and host == "mp.weixin.qq.com" and stype == "wechat"

    fake = _FakeZillizClient()
    manifest: dict[str, Any] = {"version": 1, "items": {}}
    outcome_bili, _ = dispatch_inbox_url("看个视频 https://www.bilibili.com/video/BV1test123456?spm_id_from=333", manifest, fake)
    assert outcome_bili == "queued_bili"

    outcome_xhs, _ = dispatch_inbox_url("https://www.xiaohongshu.com/explore/demo123?utm_source=share", manifest, fake)
    assert outcome_xhs == "new_channel"
    assert any(a["type"] == "new_channel_detected" for a in fake.list_alerts())
    print("   [PASS] CNB Issue, Feishu Bitable, URL normalizer & new-channel alert verified")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run CN mode unit & stdio tests")
    parser.add_argument("--live", action="store_true", help="Also run live SiliconFlow + Zilliz China ping")
    args = parser.parse_args()

    test_decay_and_diversity()
    test_mcp_rpc_and_tools()
    test_stdio_subprocess()
    test_cn_inbox_parsers()

    if args.live:
        print("5) Running live CN cloud check (SiliconFlow bge-m3 + Zilliz China) ...")
        from common import load_dotenv

        load_dotenv()
        direct = ZillizDirectClient()
        vecs = direct.embedder.embed_texts(["live cn smoke test"])
        assert len(vecs[0]) == 1024
        cols = direct.ping()
        print(f"   [PASS] Live CN check OK (bge-m3 dim=1024, collections={cols})")

    print("\nALL CN MODE TESTS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
