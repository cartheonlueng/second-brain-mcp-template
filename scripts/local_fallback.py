#!/usr/bin/env python3
"""Home-PC fallback collector for items marked `need_local` (or `pending_subtitle`) in manifest.json.

Run on any PC with residential IP:
    python scripts/local_fallback.py
"""

from __future__ import annotations

import argparse
import os
import time

from collect_bilibili import BiliClient, process_single_bili_video
from collect_inbox import process_single_wechat
from common import (
    get_alert_client,
    load_dotenv,
    load_manifest,
    save_manifest,
    sync_operational_alerts,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Retry need_local items using residential IP")
    parser.add_argument("--dry-run", action="store_true", help="Only list pending local items without fetching")
    parser.add_argument("--include-pending-subtitle", action="store_true", help="Also retry pending_subtitle Bili items")
    args = parser.parse_args()

    load_dotenv()
    manifest = load_manifest()
    worker = get_alert_client()

    retry_statuses = {"need_local"}
    if args.include_pending_subtitle:
        retry_statuses.add("pending_subtitle")

    candidates = [
        item for item in manifest["items"].values()
        if item.get("status") in retry_statuses
    ]

    if not candidates:
        print("[LOCAL FALLBACK] No items need local recovery. Everything is clean!")
        sync_operational_alerts(manifest, worker)
        return 0

    print(f"[LOCAL FALLBACK] Found {len(candidates)} item(s) to recover:")
    for it in candidates:
        print(f"  - [{it.get('source_type')}] {it.get('doc_id')} ({it.get('status')}): {it.get('url')}")

    if args.dry_run:
        return 0

    bili_client: BiliClient | None = None
    recovered = 0
    still_failed = 0

    try:
        for it in candidates:
            stype = it.get("source_type")
            url = it.get("url", "")
            if stype == "wechat":
                status, doc_id = process_single_wechat(
                    url,
                    manifest,
                    note=it.get("note"),
                    use_playwright=True,
                )
                print(f"  -> {doc_id}: {status}")
                if status == "saved":
                    recovered += 1
                else:
                    still_failed += 1
                time.sleep(1.5)

            elif stype == "bilibili":
                if bili_client is None:
                    bili_client = BiliClient(sessdata=os.environ.get("BILI_SESSDATA", ""))
                    bili_client.init_session()
                bv = it.get("bvid")
                pt = int(it.get("part", 1))
                if bv:
                    status, doc_id = process_single_bili_video(bili_client, bv, pt, manifest)
                    print(f"  -> {doc_id}: {status}")
                    if status in ("saved", "saved_asr"):
                        recovered += 1
                    else:
                        still_failed += 1
                time.sleep(1.2)
    finally:
        if bili_client is not None:
            bili_client.close()

    save_manifest(manifest)
    sync_operational_alerts(manifest, worker)
    print(f"[LOCAL FALLBACK DONE] recovered={recovered}, remaining={still_failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
