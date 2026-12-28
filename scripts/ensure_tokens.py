#!/usr/bin/env python3
"""Ensure MCP_TOKEN and INGEST_TOKEN exist with strong random values in .env."""

import secrets
from pathlib import Path


def make_token(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(32)}"


def main() -> int:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    out: list[str] = []
    seen: set[str] = set()

    for line in lines:
        if line.startswith("MCP_TOKEN="):
            val = line.split("=", 1)[1].strip()
            if not val or val.startswith("your_"):
                line = f"MCP_TOKEN={make_token('sbm_mcp')}"
                print("GENERATED: MCP_TOKEN")
            else:
                print("KEPT_EXISTING: MCP_TOKEN")
            seen.add("MCP_TOKEN")
        elif line.startswith("INGEST_TOKEN="):
            val = line.split("=", 1)[1].strip()
            if not val or val.startswith("your_"):
                line = f"INGEST_TOKEN={make_token('sbm_ing')}"
                print("GENERATED: INGEST_TOKEN")
            else:
                print("KEPT_EXISTING: INGEST_TOKEN")
            seen.add("INGEST_TOKEN")
        out.append(line)

    if "MCP_TOKEN" not in seen:
        out.append(f"MCP_TOKEN={make_token('sbm_mcp')}")
        print("APPENDED: MCP_TOKEN")
    if "INGEST_TOKEN" not in seen:
        out.append(f"INGEST_TOKEN={make_token('sbm_ing')}")
        print("APPENDED: INGEST_TOKEN")

    env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
