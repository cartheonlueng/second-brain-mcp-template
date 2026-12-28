#!/usr/bin/env python3
"""Backup Track: Clean 01_raw/ files into 02_cleaned/ via DeepSeek API (deepseek-flash off-peak).

Off-Peak Guardrail (Beijing UTC+8):
- Peak hours (2x price): Mon-Fri 09:00-12:00 and 14:00-18:00 (excluding public holidays).
- Off-Peak hours (50% discount): All other weekday hours + Saturday & Sunday all day.
- By default, refuses to spend API quota during peak hours unless `--allow-peak` is passed.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from common import (
    CLEANED_DIR,
    REPO_ROOT,
    load_dotenv,
    load_manifest,
    now_ts,
    save_manifest,
)

DEEPSEEK_API_URL = "https://api.deepseek.com/chat/completions"
LOCKED_MODEL = "deepseek-flash"  # Hard-locked to flash model to guarantee lowest off-peak cost
PROMPTS_DIR = REPO_ROOT / "state" / "prompts"

# deepseek-flash off-peak pricing (RMB per 1M tokens)
OFFPEAK_INPUT_RMB_PER_M = 1.00
OFFPEAK_OUTPUT_RMB_PER_M = 4.00


def is_beijing_off_peak(now_utc: datetime | None = None) -> tuple[bool, str]:
    tz_bj = timezone(timedelta(hours=8))
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(tz_bj)
    weekday = dt.weekday()  # 0=Mon .. 6=Sun
    hour = dt.hour
    label = dt.strftime("%Y-%m-%d %H:%M CST")
    if weekday >= 5:
        return True, f"{label} (周末全天谷价 5 折)"
    if (9 <= hour < 12) or (14 <= hour < 18):
        return False, f"{label} (工作日高峰期 2x 价)"
    return True, f"{label} (工作日非高峰谷价 5 折)"


def estimate_tokens(text: str) -> int:
    # Conservative approximation for mixed Chinese/English Markdown
    return max(100, int(len(text) * 1.1))


def cleaned_output_path(raw_path: Path, source_type: str) -> Path:
    stem = raw_path.name
    if stem.endswith(".raw.md"):
        out_name = stem[: -len(".raw.md")] + ".md"
    else:
        out_name = stem
    sub = "bilibili" if source_type == "bilibili" else ("wechat" if source_type == "wechat" else "other")
    return CLEANED_DIR / sub / out_name


def strip_markdown_fence(text: str) -> str:
    s = text.strip()
    m = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", s, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return s


def call_deepseek_clean(
    api_key: str,
    model: str,
    system_prompt: str,
    raw_markdown: str,
    source_type: str,
) -> tuple[str, dict[str, Any]]:
    user_prompt = (
        f"请严格按上述规范清洗以下 {source_type} 原始文档。\n"
        f"当前 cleaned_by 必须填 \"deepseek\"，cleaned_at 必须填 {now_ts()}。\n"
        "请直接输出完整的 Markdown 文档（从顶部 `---` YAML 开始，不要包裹在 ```markdown 代码块里）。\n\n"
        "=== 原始文档开始 ===\n"
        f"{raw_markdown}\n"
        "=== 原始文档结束 ==="
    )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    with httpx.Client(timeout=180.0) as client:
        resp = client.post(DEEPSEEK_API_URL, headers=headers, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"DeepSeek HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()

    content = strip_markdown_fence(data["choices"][0]["message"]["content"])
    usage = data.get("usage") or {}
    if not content.startswith("---") or "## 核心摘要" not in content:
        raise RuntimeError("DeepSeek output missing required YAML frontmatter or '## 核心摘要' section")
    return content + "\n", usage


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean 01_raw/ items using DeepSeek API (off-peak backup track)")
    parser.add_argument("--dry-run", action="store_true", help="Estimate tokens/cost without calling DeepSeek API")
    parser.add_argument("--allow-peak", action="store_true", help="Allow running during weekday peak hours")
    parser.add_argument("--max-items", type=int, default=10, help="Max items to clean in one run (default: 10)")
    parser.add_argument(
        "--only-older-than-days",
        type=float,
        default=0.0,
        help="Only clean raw items waiting longer than N days (e.g. 14 for overdue fallback)",
    )
    parser.add_argument("--doc-id", help="Only clean one specific doc_id")
    parser.add_argument("--push", action="store_true", help="Automatically run push_to_cloud.py after cleaning")
    args = parser.parse_args()
    model = LOCKED_MODEL

    load_dotenv()
    off_peak, time_desc = is_beijing_off_peak()
    print(f"[DEEPSEEK] Time check: {time_desc} | model={model} (locked)")

    if not args.dry_run and not off_peak and not args.allow_peak:
        print(
            "[DEEPSEEK] Current time is weekday peak (2x price). Refusing to run. "
            "Pass --allow-peak to override or run during off-peak/weekend.",
            file=sys.stderr,
        )
        return 2

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not args.dry_run and (not api_key or api_key.startswith("your_")):
        print("ERROR: DEEPSEEK_API_KEY is not configured in .env", file=sys.stderr)
        return 1

    manifest = load_manifest()
    now = now_ts()
    min_age_sec = args.only_older_than_days * 86400.0

    candidates = []
    for item in manifest["items"].values():
        if item.get("status") != "raw":
            continue
        if args.doc_id and item.get("doc_id") != args.doc_id:
            continue
        age_sec = max(0, now - int(item.get("updated_at") or 0))
        if min_age_sec > 0 and age_sec < min_age_sec:
            continue
        raw_rel = item.get("raw_path")
        if raw_rel and (REPO_ROOT / raw_rel).exists():
            candidates.append(item)

    candidates.sort(key=lambda x: int(x.get("updated_at") or 0))
    candidates = candidates[: max(1, args.max_items)]

    if not candidates:
        print("[DEEPSEEK] No matching raw items to clean.")
        return 0

    prompt_wechat = (PROMPTS_DIR / "clean_wechat.md").read_text(encoding="utf-8")
    prompt_bili = (PROMPTS_DIR / "clean_bilibili.md").read_text(encoding="utf-8")

    total_est_in = 0
    total_est_out = 0
    cleaned_count = 0

    for item in candidates:
        doc_id = item["doc_id"]
        stype = item.get("source_type", "wechat")
        raw_path = REPO_ROOT / item["raw_path"]
        raw_md = raw_path.read_text(encoding="utf-8")
        out_path = cleaned_output_path(raw_path, stype)

        est_in = estimate_tokens(raw_md) + 700
        est_out = 3000 if stype == "bilibili" else min(4500, max(1200, int(est_in * 0.75)))
        total_est_in += est_in
        total_est_out += est_out
        est_cost = (est_in / 1e6) * OFFPEAK_INPUT_RMB_PER_M + (est_out / 1e6) * OFFPEAK_OUTPUT_RMB_PER_M

        if args.dry_run:
            print(
                f"  [DRY] {doc_id} ({stype}) -> {out_path.relative_to(REPO_ROOT).as_posix()} "
                f"| est_in~{est_in} tok, est_out~{est_out} tok, off-peak~¥{est_cost:.4f}"
            )
            continue

        print(f"- Cleaning {doc_id} ({stype}) via {model} ...")
        sys_prompt = prompt_bili if stype == "bilibili" else prompt_wechat
        cleaned_md, usage = call_deepseek_clean(api_key, model, sys_prompt, raw_md, stype)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(cleaned_md, encoding="utf-8")

        item["cleaned_path"] = out_path.relative_to(REPO_ROOT).as_posix()
        item["cleaned_by"] = f"deepseek:{model}"
        item["status"] = "cleaned"
        item["updated_at"] = now_ts()
        cleaned_count += 1
        print(f"  -> saved {item['cleaned_path']} | usage={usage}")
        time.sleep(1.0)

    if args.dry_run:
        total_cost = (
            (total_est_in / 1e6) * OFFPEAK_INPUT_RMB_PER_M
            + (total_est_out / 1e6) * OFFPEAK_OUTPUT_RMB_PER_M
        )
        print(
            f"[DRY SUMMARY] items={len(candidates)}, est_in~{total_est_in}, "
            f"est_out~{total_est_out}, off-peak total~¥{total_cost:.4f}"
        )
        return 0

    save_manifest(manifest)
    print(f"[DEEPSEEK DONE] cleaned={cleaned_count}")

    if args.push and cleaned_count > 0:
        proc = subprocess.run(
            [sys.executable, "-u", str(REPO_ROOT / "scripts" / "push_to_cloud.py")],
            cwd=str(REPO_ROOT),
            check=False,
        )
        return proc.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
