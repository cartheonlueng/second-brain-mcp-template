#!/usr/bin/env python3
"""Local stdio MCP Server for China-domestic (CN) mode — zero proxy, zero ICP filing, ¥0/month.

Speaks standard newline-delimited JSON-RPC 2.0 MCP over stdio (compatible with Antigravity,
Cursor, Claude Code, Cherry Studio, Trae, Windsurf, etc.) and connects directly to:
- Zilliz Cloud China Free (cloud.zilliz.com.cn)
- SiliconFlow China free BAAI/bge-m3 (api.siliconflow.cn)

Exposes the exact same 7 tools, dsh-fish-memory half-life decay model, recall reinforcement,
>0.90 dedup guard, per-document diversity cap, and passive [System Notice] alerts as the
Cloudflare Worker edition.
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from common import load_dotenv  # noqa: E402
from zilliz_direct import (  # noqa: E402
    DEDUP_SIMILARITY_THRESHOLD,
    ZillizDirectClient,
    build_reinforced_record,
    clamp01,
    format_system_notice,
    score_and_rank_memories,
    sha256_hex,
)

SUPPORTED_PROTOCOL_VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]

TOOLS_DEFINITION: list[dict[str, Any]] = [
    {
        "name": "search_knowledge",
        "description": (
            "在个人云端知识库（微信公众号文章、B 站视频笔记、收藏文档）中执行 Dense + BM25 混合检索。"
            "回答涉及用户看过/收藏过的资料时优先调用，并在回答中附上返回的原文链接或 B 站精确时间戳链接。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "自然语言检索问题或关键词"},
                "source_type": {
                    "type": "string",
                    "description": "可选，按来源过滤：bilibili / wechat / web",
                },
                "author": {"type": "string", "description": "可选，按 UP 主或公众号名称过滤"},
                "chunk_type": {
                    "type": "string",
                    "enum": ["summary", "detail"],
                    "description": "可选，summary 仅搜摘要卡，detail 仅搜细节章节",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 20,
                    "default": 6,
                    "description": "返回条数，默认 6",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "save_knowledge",
        "description": "将对话中整理好的总结、笔记或外部资料直接写入个人知识库（personal_knowledge）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "文档标题"},
                "content": {"type": "string", "description": "Markdown 正文内容"},
                "source_type": {
                    "type": "string",
                    "default": "note",
                    "description": "来源类型：note / wechat / bilibili / web",
                },
                "chunk_type": {
                    "type": "string",
                    "enum": ["summary", "detail"],
                    "default": "summary",
                },
                "source_url": {"type": "string", "description": "可选，原始出处链接"},
                "author": {"type": "string", "description": "可选，作者/UP主/公众号名"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选，主题标签列表",
                },
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "search_memory",
        "description": (
            "检索跨设备长期记忆（ai_memory）。融合语义相似度与基于时间半衰期的活跃度重排"
            "（dsh-fish-memory 模型），并自动强化被召回记忆的活跃度。遇到用户个人偏好、设备环境、既往项目决策时先调用此工具。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要回忆的主题、偏好或上下文"},
                "category": {
                    "type": "string",
                    "enum": ["profile", "preference", "decision", "project", "temp"],
                    "description": "可选，按记忆分类过滤",
                },
                "scope": {
                    "type": "string",
                    "description": "可选，按作用域过滤（如 global 或 project:xxx）",
                },
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 15,
                    "default": 5,
                    "description": "返回条数，默认 5",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "save_memory",
        "description": (
            "写入一条原子化的跨设备长期记忆。仅记录跨会话有长期价值的事实"
            "（个人背景、稳定偏好、关键决策、阶段性项目状态），不要记录一次性琐碎对话。内置相似度 > 0.90 防重拦截。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "精炼、原子化的事实陈述（第三人称或清晰主语）",
                },
                "category": {
                    "type": "string",
                    "enum": ["profile", "preference", "decision", "project", "temp"],
                    "default": "preference",
                    "description": "profile/preference(极慢衰减) / decision(慢衰减) / project(中衰减) / temp(快速自然淡出)",
                },
                "scope": {
                    "type": "string",
                    "default": "global",
                    "description": "global 或 project:<name>",
                },
                "importance": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "default": 0.6,
                    "description": "重要度 0.0~1.0（普通0.3 / 较重要0.6 / 核心0.9）",
                },
                "source_client": {
                    "type": "string",
                    "default": "mcp-local-cn",
                    "description": "写入客户端标识",
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "update_memory",
        "description": "更新一条已有记忆的内容、重要度、分类或作用域（用于纠错或更新过时的项目状态/偏好），并刷新其时间活跃度。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "要更新的记忆 ID"},
                "new_content": {"type": "string", "description": "更新后的记忆内容"},
                "category": {
                    "type": "string",
                    "enum": ["profile", "preference", "decision", "project", "temp"],
                },
                "scope": {"type": "string"},
                "importance": {"type": "number", "minimum": 0, "maximum": 1},
            },
            "required": ["memory_id", "new_content"],
        },
    },
    {
        "name": "delete_memory",
        "description": "软归档一条失效或错误的记忆（将 status 标记为 archived，不再参与召回）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "memory_id": {"type": "string", "description": "要归档的记忆 ID"},
            },
            "required": ["memory_id"],
        },
    },
    {
        "name": "manage_alerts",
        "description": "查看或清除系统运维告警（如 bili_cookie_expired、new_channel_detected、raw_backlog_high、need_local_pending）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "clear"],
                    "default": "list",
                },
                "alert_type": {
                    "type": "string",
                    "description": "当 action=clear 时必填，要清除的告警类型名",
                },
            },
            "required": ["action"],
        },
    },
]


def _tool_text(text: str, is_error: bool = False) -> dict[str, Any]:
    res: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        res["isError"] = True
    return res


def _run_async_reinforce(client: ZillizDirectClient, records: list[dict[str, Any]]) -> None:
    def _worker() -> None:
        try:
            client.upsert_memory_records(records)
        except Exception as exc:
            print(f"[MCP-CN] Async memory reinforce failed: {exc}", file=sys.stderr)

    t = threading.Thread(target=_worker, daemon=True)
    t.start()


def handle_tool_call(
    client: ZillizDirectClient,
    name: str,
    args: dict[str, Any],
    *,
    async_reinforce: bool = True,
) -> dict[str, Any]:
    now_sec = int(time.time())

    def attach_notice(base_text: str) -> str:
        try:
            alerts = client.list_alerts()
            return base_text + format_system_notice(alerts)
        except Exception:
            return base_text

    if name == "search_knowledge":
        query = str(args.get("query") or "").strip()
        if not query:
            return _tool_text("参数错误：query 不能为空。", is_error=True)

        results = client.hybrid_search_knowledge(
            query=query,
            source_type=str(args["source_type"]) if args.get("source_type") else None,
            author=str(args["author"]) if args.get("author") else None,
            chunk_type=str(args["chunk_type"]) if args.get("chunk_type") else None,
            top_k=int(args.get("top_k") or 6),
        )
        if not results:
            return _tool_text(attach_notice("未在个人知识库中检索到相关内容。"))

        blocks: list[str] = []
        for idx, r in enumerate(results, start=1):
            meta_parts = [
                f"来源: {r.get('source_type', '')}",
                f"作者: {r['author']}" if r.get("author") else "",
                f"类型: {r.get('chunk_type', '')}",
                f"标签: {r['tags']}" if r.get("tags") else "",
            ]
            meta_line = " | ".join(p for p in meta_parts if p)
            url_line = f"\n链接: {r['source_url']}" if r.get("source_url") else ""
            blocks.append(f"### [{idx}] {r.get('title', '')}\n{meta_line}{url_line}\n\n{r.get('content', '')}")
        return _tool_text(attach_notice("\n\n---\n\n".join(blocks)))

    if name == "save_knowledge":
        title = str(args.get("title") or "").strip()
        content = str(args.get("content") or "").strip()
        if not title or not content:
            return _tool_text("参数错误：title 和 content 均不能为空。", is_error=True)

        source_type = str(args.get("source_type") or "note")
        chunk_type = "detail" if args.get("chunk_type") == "detail" else "summary"
        source_url = str(args.get("source_url") or "")
        author = str(args.get("author") or "")
        raw_tags = args.get("tags")
        tags = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else []

        doc_hash = sha256_hex(f"{source_type}:{title}:{source_url}")[:16]
        doc_id = f"{source_type}_{doc_hash}"

        res = client.upsert_knowledge_chunks(
            [
                {
                    "doc_id": doc_id,
                    "chunk_index": 0,
                    "source_type": source_type,
                    "chunk_type": chunk_type,
                    "title": title,
                    "author": author,
                    "source_url": source_url,
                    "tags": tags,
                    "content": content,
                }
            ]
        )
        ids_str = ", ".join(res.get("ids") or [])
        return _tool_text(f"已写入个人知识库：doc_id={doc_id}，切片 ID={ids_str}")

    if name == "search_memory":
        query = str(args.get("query") or "").strip()
        if not query:
            return _tool_text("参数错误：query 不能为空。", is_error=True)

        top_k = max(1, min(15, int(args.get("top_k") or 5)))
        query_vector = client.embedder.embed_texts([query])[0]
        raw_candidates = client.search_memories_raw(
            query_vector,
            category=str(args["category"]) if args.get("category") else None,
            scope=str(args["scope"]) if args.get("scope") else None,
            limit=30,
        )
        if not raw_candidates:
            return _tool_text(attach_notice("长期记忆库中暂无匹配记录。"))

        ranked = score_and_rank_memories(raw_candidates, now_sec, top_k)

        reinforced = [
            build_reinforced_record(item, now_sec)
            for item in ranked
            if isinstance(item["record"].get("dense_vector"), list)
            and len(item["record"]["dense_vector"]) == 1024
        ]
        if reinforced:
            if async_reinforce:
                _run_async_reinforce(client, reinforced)
            else:
                client.upsert_memory_records(reinforced)

        lines: list[str] = []
        for idx, item in enumerate(ranked, start=1):
            r = item["record"]
            ts = int(r.get("updated_at") or r.get("created_at") or now_sec)
            updated_date = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
            lines.append(
                f"{idx}. [id={r['id']}] ({r.get('category')} | scope={r.get('scope')} | "
                f"imp={float(r.get('importance', 0.5)):.2f} | score={item['final_score']:.3f} "
                f"[sim={item['similarity']:.3f}, act={item['decayed_activation']:.2f}, "
                f"halfLife={round(item['half_life_days'])}d, age={item['age_days']:.1f}d] | "
                f"updated={updated_date})\n   {r.get('content', '')}"
            )
        return _tool_text(attach_notice("\n\n".join(lines)))

    if name == "save_memory":
        content = str(args.get("content") or "").strip()
        if not content:
            return _tool_text("参数错误：content 不能为空。", is_error=True)

        category = str(args.get("category") or "preference")
        scope = str(args.get("scope") or "global")
        importance = clamp01(args.get("importance", 0.6))
        source_client = str(args.get("source_client") or "mcp-local-cn")

        vector = client.embedder.embed_texts([content])[0]
        nearby = client.search_memories_raw(vector, limit=3)
        dup = next(
            (m for m in nearby if float(m.get("distance") or 0.0) >= DEDUP_SIMILARITY_THRESHOLD),
            None,
        )
        if dup:
            if isinstance(dup.get("dense_vector"), list) and len(dup["dense_vector"]) == 1024:
                refreshed = dict(dup)
                refreshed.pop("distance", None)
                refreshed["last_accessed_at"] = now_sec
                refreshed["access_count"] = int(dup.get("access_count") or 0) + 1
                refreshed["activation"] = min(2.0, float(dup.get("activation") or 1.0) + 0.2)
                if async_reinforce:
                    _run_async_reinforce(client, [refreshed])
                else:
                    client.upsert_memory_records([refreshed])
            sim_val = float(dup.get("distance") or 0.0)
            return _tool_text(
                f"检测到高度相似的已有记忆（相似度={sim_val:.3f}），已自动跳过重复写入并刷新原记忆活跃度。\n"
                f"已有记忆 id={dup['id']}：{dup.get('content', '')}\n"
                f"如需修改内容，请调用 update_memory(memory_id=\"{dup['id']}\", new_content=...)。"
            )

        new_record = {
            "id": str(uuid.uuid4()),
            "category": category,
            "scope": scope,
            "importance": importance,
            "activation": 1.0,
            "access_count": 1,
            "created_at": now_sec,
            "updated_at": now_sec,
            "last_accessed_at": now_sec,
            "status": "active",
            "content": content[:16000],
            "source_client": source_client[:60],
            "dense_vector": vector,
        }
        client.upsert_memory_records([new_record])
        return _tool_text(
            f"长期记忆已保存：id={new_record['id']} (category={category}, scope={scope}, importance={importance})"
        )

    if name == "update_memory":
        memory_id = str(args.get("memory_id") or "").strip()
        new_content = str(args.get("new_content") or "").strip()
        if not memory_id or not new_content:
            return _tool_text("参数错误：memory_id 和 new_content 均不能为空。", is_error=True)

        existing = client.get_memory_by_id(memory_id)
        if not existing:
            return _tool_text(f"未找到 id={memory_id} 的记忆。", is_error=True)

        new_vector = client.embedder.embed_texts([new_content])[0]
        updated = dict(existing)
        updated.pop("distance", None)
        updated["content"] = new_content[:16000]
        updated["category"] = str(args["category"]) if args.get("category") else existing.get("category", "preference")
        updated["scope"] = str(args["scope"]) if args.get("scope") else existing.get("scope", "global")
        updated["importance"] = (
            clamp01(args["importance"]) if args.get("importance") is not None else clamp01(existing.get("importance", 0.6))
        )
        updated["activation"] = max(1.0, float(existing.get("activation") or 1.0))
        updated["updated_at"] = now_sec
        updated["last_accessed_at"] = now_sec
        updated["status"] = "active"
        updated["dense_vector"] = new_vector

        client.upsert_memory_records([updated])
        return _tool_text(f"记忆已更新：id={memory_id}")

    if name == "delete_memory":
        memory_id = str(args.get("memory_id") or "").strip()
        if not memory_id:
            return _tool_text("参数错误：memory_id 不能为空。", is_error=True)

        existing = client.get_memory_by_id(memory_id)
        if not existing:
            return _tool_text(f"未找到 id={memory_id} 的记忆。", is_error=True)

        archived = dict(existing)
        archived.pop("distance", None)
        archived["status"] = "archived"
        archived["updated_at"] = now_sec
        client.upsert_memory_records([archived])
        return _tool_text(f"记忆已软归档（archived）：id={memory_id}")

    if name == "manage_alerts":
        action = str(args.get("action") or "list")
        if action == "clear":
            alert_type = str(args.get("alert_type") or "").strip()
            if not alert_type:
                return _tool_text("参数错误：action=clear 时必须提供 alert_type。", is_error=True)
            client.clear_alert(alert_type)
            return _tool_text(f"已清除系统告警：{alert_type}")

        alerts = client.list_alerts()
        if not alerts:
            return _tool_text("当前没有任何待处理的系统告警，系统状态正常。")

        formatted = []
        for a in alerts:
            iso = datetime.fromtimestamp(int(a.get("updated_at") or 0), tz=timezone.utc).isoformat()
            formatted.append(f"- [{a.get('type')}] ({a.get('severity')}) {a.get('message')} (updated={iso})")
        return _tool_text("\n".join(formatted))

    return _tool_text(f"未知工具：{name}", is_error=True)


def process_rpc_message(
    msg: dict[str, Any],
    client: ZillizDirectClient,
    *,
    async_reinforce: bool = True,
) -> dict[str, Any] | None:
    is_notification = "id" not in msg
    req_id = msg.get("id")

    if msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32600, "message": "Invalid JSON-RPC Request"},
        }

    method: str = msg["method"]
    params: dict[str, Any] = msg.get("params") or {}

    if method.startswith("notifications/"):
        return None

    try:
        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or "")
            negotiated = (
                client_ver
                if client_ver in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "second-brain-mcp-cn", "version": "1.0.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_DEFINITION}}

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") or {}
            result = handle_tool_call(
                client, tool_name, tool_args, async_reinforce=async_reinforce
            )
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except Exception as exc:
        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32603, "message": f"Internal error: {exc}"},
        }


def serve_stdio() -> int:
    load_dotenv(REPO_ROOT / ".env")
    client = ZillizDirectClient()

    # Ensure UTF-8 stdio on Windows
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error: invalid JSON"},
            }
            sys.stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        if isinstance(payload, list):
            responses = []
            for item in payload:
                if isinstance(item, dict):
                    resp = process_rpc_message(item, client)
                    if resp is not None:
                        responses.append(resp)
            if responses:
                sys.stdout.write(json.dumps(responses, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        elif isinstance(payload, dict):
            resp = process_rpc_message(payload, client)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
