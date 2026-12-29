#!/usr/bin/env python3
"""Parse cleaned Markdown files in 02_cleaned/ and incrementally push chunks to Worker /ingest.

Features:
- Extracts summary section (`## 核心摘要与结论`) as chunk_type="summary".
- Splits detail subsections (`### ...`) under `## 正文精修` / `## 分段精炼笔记` as chunk_type="detail".
- Parses Bilibili `[MM:SS]` / `[HH:MM:SS]` timestamps from `###` headings and constructs exact
  jump URLs (`https://www.bilibili.com/video/BVxxx?t=秒数`).
- Prepends concise context breadcrumbs so isolated chunks retain full subject context.
- Performs content_hash incremental diffing against state/manifest.json so unchanged chunks
  are never re-embedded or re-uploaded unless `--force` is passed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from common import (
    CLEANED_DIR,
    REPO_ROOT,
    WorkerClient,
    get_alert_client,
    load_dotenv,
    load_manifest,
    now_ts,
    save_manifest,
    sync_operational_alerts,
)
from zilliz_direct import ZillizDirectClient

MAX_CHUNK_CHARS = 1800
INGEST_BATCH_SIZE = 10

TS_HEADING_RE = re.compile(r"^\[(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\]\s*(.*)$")


def parse_frontmatter_and_body(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.replace("\r\n", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized
    end_idx = normalized.find("\n---\n", 4)
    if end_idx == -1:
        return {}, normalized

    fm_block = normalized[4:end_idx]
    body = normalized[end_idx + 5 :].strip()
    meta: dict[str, Any] = {}

    for raw_line in fm_block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val_str = raw_val.strip()
        if not val_str:
            continue
        try:
            meta[key] = json.loads(val_str)
        except Exception:
            if val_str.startswith("'") and val_str.endswith("'"):
                meta[key] = val_str[1:-1]
            elif val_str.lower() in ("true", "false"):
                meta[key] = val_str.lower() == "true"
            elif re.fullmatch(r"-?\d+", val_str):
                meta[key] = int(val_str)
            elif re.fullmatch(r"-?\d+\.\d+", val_str):
                meta[key] = float(val_str)
            else:
                meta[key] = val_str
    return meta, body


def parse_timestamp_heading(heading: str) -> tuple[int | None, str]:
    m = TS_HEADING_RE.match(heading.strip())
    if not m:
        return None, heading.strip()
    hours = int(m.group(1) or 0)
    mins = int(m.group(2))
    secs = int(m.group(3))
    clean_title = m.group(4).strip() or heading.strip()
    return hours * 3600 + mins * 60 + secs, clean_title


def build_bili_jump_url(base_url: str, bvid: str | None, part: int, start_sec: int | None) -> str:
    if not bvid:
        return base_url
    url = f"https://www.bilibili.com/video/{bvid}"
    params: list[str] = []
    if part and part > 1:
        params.append(f"p={part}")
    if start_sec is not None and start_sec > 0:
        params.append(f"t={start_sec}")
    return f"{url}?{'&'.join(params)}" if params else url


def split_long_text(text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    stripped = text.strip()
    if len(stripped) <= max_chars:
        return [stripped] if stripped else []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", stripped) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append(current.strip())
                current = ""
            # Hard split unusually long single paragraph on sentence boundaries / max_chars
            start = 0
            while start < len(para):
                chunks.append(para[start : start + max_chars].strip())
                start += max_chars
            continue

        if current and len(current) + 2 + len(para) > max_chars:
            chunks.append(current.strip())
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current.strip())
    return chunks


def extract_sections(body: str) -> tuple[str, list[tuple[str, str]]]:
    """Extract (summary_text, [(subsection_heading, subsection_body), ...])."""
    lines = body.splitlines()
    current_h2 = ""
    current_h3 = ""
    summary_lines: list[str] = []
    detail_sections: list[tuple[str, list[str]]] = []
    fallback_detail_lines: list[str] = []

    for line in lines:
        if line.startswith("# ") and not line.startswith("## "):
            continue
        if line.startswith("## "):
            current_h2 = line[3:].strip()
            current_h3 = ""
            continue
        if line.startswith("### "):
            current_h3 = line[4:].strip()
            detail_sections.append((current_h3, []))
            continue

        if "核心摘要" in current_h2 or "摘要" in current_h2:
            summary_lines.append(line)
        elif detail_sections:
            detail_sections[-1][1].append(line)
        else:
            fallback_detail_lines.append(line)

    summary_text = "\n".join(summary_lines).strip()
    details = [
        (heading, "\n".join(sec_lines).strip())
        for heading, sec_lines in detail_sections
        if "\n".join(sec_lines).strip()
    ]
    if not details:
        fb = "\n".join(fallback_detail_lines).strip()
        if fb:
            details = [("正文", fb)]
    return summary_text, details


def build_chunks_for_file(md_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw_text = md_path.read_text(encoding="utf-8")
    meta, body = parse_frontmatter_and_body(raw_text)

    doc_id = str(meta.get("doc_id") or "").strip()
    if not doc_id:
        raise ValueError(f"Missing doc_id in frontmatter of {md_path}")

    source_type = str(meta.get("source_type") or "note")
    privacy_level = str(meta.get("privacy_level") or "default")
    title = str(meta.get("title") or md_path.stem)
    author = str(meta.get("author") or "")
    source_url = str(meta.get("source_url") or "")
    published_at = int(meta.get("published_at") or now_ts())
    bvid = str(meta.get("bvid") or "") or None
    part = int(meta.get("part") or 1)
    raw_tags = meta.get("tags") or []
    tags = [str(t).strip() for t in raw_tags] if isinstance(raw_tags, list) else [
        t.strip() for t in str(raw_tags).split(",") if t.strip()
    ]

    source_label_map = {"wechat": "公众号", "bilibili": "B站", "note": "笔记", "web": "网页"}
    source_label = source_label_map.get(source_type, source_type)
    author_part = f"({author})" if author else ""
    tags_part = f" | 标签: {', '.join(tags)}" if tags else ""

    summary_text, detail_sections = extract_sections(body)
    chunks: list[dict[str, Any]] = []
    chunk_idx = 0

    if summary_text:
        breadcrumb = f"[{source_label}{author_part} | {title}{tags_part} | 核心摘要]"
        full_content = f"{breadcrumb}\n\n{summary_text}"
        c_hash = hashlib.sha256(full_content.encode("utf-8")).hexdigest()
        chunks.append(
            {
                "id": f"{doc_id}#{chunk_idx}",
                "doc_id": doc_id,
                "chunk_index": chunk_idx,
                "source_type": source_type,
                "privacy_level": privacy_level,
                "chunk_type": "summary",
                "title": title,
                "author": author,
                "source_url": source_url,
                "published_at": published_at,
                "tags": tags,
                "content_hash": c_hash,
                "content": full_content,
                "extra_meta": {
                    "bvid": bvid,
                    "part": part if bvid else None,
                    "section": "核心摘要与结论",
                    "cleaned_file": md_path.relative_to(REPO_ROOT).as_posix(),
                },
            }
        )
        chunk_idx += 1

    for heading, sec_body in detail_sections:
        start_sec, clean_heading = (
            parse_timestamp_heading(heading) if source_type == "bilibili" else (None, heading)
        )
        chunk_url = (
            build_bili_jump_url(source_url, bvid, part, start_sec)
            if source_type == "bilibili"
            else source_url
        )
        sub_parts = split_long_text(sec_body, MAX_CHUNK_CHARS)
        for sub_i, sub_text in enumerate(sub_parts):
            sec_tag = f"{heading} (续{sub_i + 1})" if sub_i > 0 else heading
            breadcrumb = f"[{source_label}{author_part} | {title} | 章节: {sec_tag}]"
            full_content = f"{breadcrumb}\n\n{sub_text}"
            c_hash = hashlib.sha256(full_content.encode("utf-8")).hexdigest()
            chunks.append(
                {
                    "id": f"{doc_id}#{chunk_idx}",
                    "doc_id": doc_id,
                    "chunk_index": chunk_idx,
                    "source_type": source_type,
                    "privacy_level": privacy_level,
                    "chunk_type": "detail",
                    "title": title,
                    "author": author,
                    "source_url": chunk_url,
                    "published_at": published_at,
                    "tags": tags,
                    "content_hash": c_hash,
                    "content": full_content,
                    "extra_meta": {
                        "bvid": bvid,
                        "part": part if bvid else None,
                        "start_sec": start_sec,
                        "section": clean_heading,
                        "cleaned_file": md_path.relative_to(REPO_ROOT).as_posix(),
                    },
                }
            )
            chunk_idx += 1

    return meta, chunks


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Incrementally push 02_cleaned/ docs to Worker /ingest (overseas) or Zilliz+SiliconFlow directly (CN mode)"
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview chunks to upload without calling cloud API")
    parser.add_argument("--force", action="store_true", help="Force re-upload all chunks ignoring content_hash")
    parser.add_argument("--doc-id", help="Only process a single doc_id")
    parser.add_argument("--file", help="Only process a specific cleaned markdown file path")
    parser.add_argument(
        "--mode",
        choices=["auto", "worker", "cn"],
        default="auto",
        help="Push backend: auto (respects DEPLOY_MODE / WORKER_BASE_URL), worker, or cn (direct Zilliz + SiliconFlow)",
    )
    args = parser.parse_args()

    load_dotenv()
    manifest = load_manifest()
    worker = WorkerClient()
    direct = ZillizDirectClient()

    env_mode = os.environ.get("DEPLOY_MODE", "").strip().lower()
    if args.mode == "cn" or (args.mode == "auto" and (env_mode == "cn" or not worker.enabled)):
        use_direct = True
    else:
        use_direct = False

    if not args.dry_run:
        if use_direct:
            if not direct.enabled or not direct.embedder.enabled:
                print(
                    "ERROR: CN direct mode requires ZILLIZ_ENDPOINT, ZILLIZ_TOKEN, and SILICONFLOW_API_KEY in .env",
                    file=sys.stderr,
                )
                return 1
            print(f"[PUSH] Using CN direct mode (SiliconFlow {direct.embedder.model} -> Zilliz Cloud)")
        elif not worker.enabled:
            print("ERROR: WORKER_BASE_URL and INGEST_TOKEN must be configured in .env", file=sys.stderr)
            return 1

    if args.file:
        md_files = [Path(args.file).resolve()]
    else:
        md_files = sorted(p for p in CLEANED_DIR.rglob("*.md") if p.is_file())

    if not md_files:
        print("[PUSH] No cleaned markdown files found in 02_cleaned/.")
        return 0

    total_docs = 0
    total_uploaded = 0
    total_skipped = 0

    for md_path in md_files:
        meta, chunks = build_chunks_for_file(md_path)
        doc_id = str(meta["doc_id"])
        if args.doc_id and doc_id != args.doc_id:
            continue

        entry = manifest["items"].setdefault(
            doc_id,
            {
                "doc_id": doc_id,
                "source_type": meta.get("source_type", "note"),
                "title": meta.get("title", md_path.stem),
                "author": meta.get("author", ""),
                "url": meta.get("source_url", ""),
            },
        )
        old_hashes: dict[str, str] = entry.get("chunk_hashes") or {}

        to_upload = [
            c for c in chunks
            if args.force or old_hashes.get(c["id"]) != c["content_hash"]
        ]
        skipped = len(chunks) - len(to_upload)
        total_skipped += skipped

        rel_cleaned = md_path.relative_to(REPO_ROOT).as_posix()
        print(
            f"- {doc_id} ({meta.get('title', '')[:32]}): "
            f"total_chunks={len(chunks)}, to_upload={len(to_upload)}, unchanged={skipped}"
        )

        if args.dry_run:
            for c in to_upload[:3]:
                print(f"    [DRY] {c['id']} ({c['chunk_type']}) url={c['source_url']} len={len(c['content'])}")
            total_docs += 1
            continue

        for i in range(0, len(to_upload), INGEST_BATCH_SIZE):
            batch = to_upload[i : i + INGEST_BATCH_SIZE]
            if use_direct:
                res = direct.upsert_knowledge_chunks(batch)
            else:
                res = worker._request("POST", "/ingest", {"chunks": batch})
            if not res.get("ok"):
                raise RuntimeError(f"Ingest returned error for {doc_id}: {res}")
            total_uploaded += len(batch)

        entry["cleaned_path"] = rel_cleaned
        entry["tags"] = meta.get("tags") or []
        entry["cleaned_by"] = meta.get("cleaned_by") or entry.get("cleaned_by") or "antigravity"
        entry["chunk_count"] = len(chunks)
        entry["chunk_hashes"] = {c["id"]: c["content_hash"] for c in chunks}
        entry["status"] = "indexed"
        entry["indexed_at"] = now_ts()
        entry["updated_at"] = now_ts()
        total_docs += 1

    if not args.dry_run:
        save_manifest(manifest)
        sync_operational_alerts(manifest, direct if use_direct else get_alert_client())

    print(
        f"[PUSH DONE] docs={total_docs}, uploaded_chunks={total_uploaded}, "
        f"skipped_unchanged={total_skipped}, dry_run={args.dry_run}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
