#!/usr/bin/env python3
"""Configure Antigravity global mcp_config.json for second-brain and run a live MCP test."""

import json
import time
import urllib.error
import urllib.request
from pathlib import Path


def load_env(env_path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    env = load_env(repo_root / ".env")
    base_url = env["WORKER_BASE_URL"].rstrip("/")
    mcp_url = f"{base_url}/mcp"
    mcp_token = env["MCP_TOKEN"]

    # 1. Write global Antigravity mcp_config.json (preserving any existing servers)
    cfg_path = Path.home() / ".gemini" / "config" / "mcp_config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg: dict = {"mcpServers": {}}
    if cfg_path.exists():
        raw = cfg_path.read_text(encoding="utf-8").strip()
        if raw:
            cfg = json.loads(raw)
            cfg.setdefault("mcpServers", {})

    cfg["mcpServers"]["second-brain"] = {
        "url": mcp_url,
        "headers": {
            "Authorization": f"Bearer {mcp_token}",
        },
    }
    cfg_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[1/6] Configured Antigravity MCP: {cfg_path} (server=second-brain, url={mcp_url})")

    rules_src = repo_root / "docs" / "second_brain_rules.md"
    rules_dst = Path.home() / ".gemini" / "config" / "AGENTS.md"
    if rules_src.exists() and not rules_dst.exists():
        rules_dst.write_text(rules_src.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"      Installed global AI rules: {rules_dst}")

    def req(method: str, payload: dict | None = None, accept: str = "application/json, text/event-stream"):
        headers = {
            "Authorization": f"Bearer {mcp_token}",
            "Accept": accept,
            "User-Agent": "antigravity-mcp-test/1.0",
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        r = urllib.request.Request(mcp_url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")

    # 2. initialize
    st, body = req(
        "POST",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "antigravity", "version": "1.0"},
            },
        },
    )
    init_json = json.loads(body)
    print(
        f"[2/6] initialize -> HTTP {st}, protocol={init_json['result']['protocolVersion']}, "
        f"server={init_json['result']['serverInfo']}"
    )

    # 3. Streamable HTTP transport checks
    st_n, _ = req("POST", {"jsonrpc": "2.0", "method": "notifications/initialized"})
    st_g, _ = req("GET")
    st_d, _ = req("DELETE")
    print(
        f"[3/6] Streamable HTTP compliance -> notification={st_n} (expect 202), "
        f"GET={st_g} (expect 405), DELETE={st_d} (expect 200)"
    )

    # 4. tools/list
    st, body = req("POST", {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    tools = json.loads(body)["result"]["tools"]
    print(f"[4/6] tools/list -> {len(tools)} tools: " + ", ".join(t["name"] for t in tools))

    # 5. save_memory (real baseline user profile)
    st, body = req(
        "POST",
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "save_memory",
                "arguments": {
                    "content": (
                        "初始化测试画像：已接入个人云端第二大脑 Remote MCP，在多台电脑与手机端间共享个人知识库与长期记忆；"
                        "偏好低成本 Serverless 云端方案，微信公众号通过手机快捷指令直推收件箱，B 站通过公开收藏夹异步收集。"
                    ),
                    "category": "profile",
                    "scope": "global",
                    "importance": 0.9,
                    "source_client": "antigravity",
                },
            },
        },
    )
    print("[5/6] save_memory -> " + json.loads(body)["result"]["content"][0]["text"])

    time.sleep(2)

    # 6. search_memory (live recall with dsh-fish-memory decay metrics)
    st, body = req(
        "POST",
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "search_memory",
                "arguments": {
                    "query": "用户平时用什么手机和电脑，怎么收集微信和B站资料？",
                    "top_k": 3,
                },
            },
        },
    )
    print("[6/6] search_memory live output:\n" + json.loads(body)["result"]["content"][0]["text"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
