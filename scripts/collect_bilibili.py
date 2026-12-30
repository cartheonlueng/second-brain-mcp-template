#!/usr/bin/env python3
"""Collect Bilibili videos from public favorites folder (and inbox Bili links) into 01_raw/bilibili/.

Guardrails & Rules:
- Favorites folder (BILI_FAV_FID) is treated as a one-way trigger; unfavoriting never deletes records.
- Default single-P processing (P1 or explicit ?p=N from URL).
- Subtitle extraction uses official WBI signing (/x/player/wbi/v2) + SESSDATA cookie.
- If BILI_SESSDATA is missing or expired, still records new videos from public folder as
  `pending_subtitle` and pushes `bili_cookie_expired` alert for local Agent reminder.
- If a video has no subtitles:
  - duration > 3600s -> mark `too_long_skip` and raise alert.
  - duration <= 3600s -> mark `needs_asr` (picked up in Phase 3 via SiliconFlow SenseVoiceSmall).
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from functools import reduce
from hashlib import md5
from pathlib import Path
from typing import Any

import httpx

from asr_siliconflow import SILICONFLOW_ASR_MODEL, transcribe_bilibili_video
from common import (
    RAW_DIR,
    build_frontmatter,
    get_alert_client,
    load_dotenv,
    load_manifest,
    now_ts,
    save_manifest,
    slugify_filename,
    sync_operational_alerts,
)

MAX_ASR_DURATION_SEC = 3600  # 60-minute guardrail

MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

BILI_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}


def get_mixin_key(orig: str) -> str:
    return reduce(lambda s, i: s + orig[i], MIXIN_KEY_ENC_TAB, "")[:32]


def sign_wbi(params: dict[str, Any], img_key: str, sub_key: str) -> dict[str, Any]:
    mixin_key = get_mixin_key(img_key + sub_key)
    signed = {
        k: "".join(ch for ch in str(v) if ch not in "!'()*")
        for k, v in params.items()
    }
    signed["wts"] = round(time.time())
    query = urllib.parse.urlencode(sorted(signed.items()))
    signed["w_rid"] = md5(f"{query}{mixin_key}".encode("utf-8")).hexdigest()
    return signed


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def extract_bvid_and_part(url: str, client: httpx.Client) -> tuple[str | None, int]:
    target_url = url
    if "b23.tv" in url:
        try:
            r = client.get(url, follow_redirects=True, timeout=15)
            target_url = str(r.url)
        except Exception:
            pass
    m = re.search(r"(BV[0-9A-Za-z]{10})", target_url)
    if not m:
        return None, 1
    parsed = urllib.parse.urlparse(target_url)
    qs = urllib.parse.parse_qs(parsed.query)
    part = 1
    if "p" in qs:
        try:
            part = max(1, int(qs["p"][0]))
        except ValueError:
            part = 1
    return m.group(1), part


class BiliClient:
    def __init__(self, sessdata: str = ""):
        self.sessdata = sessdata.strip()
        if self.sessdata.startswith("your_"):
            self.sessdata = ""
        self.client = httpx.Client(headers=dict(BILI_HEADERS), follow_redirects=True, timeout=20)
        if self.sessdata:
            self.client.cookies.set("SESSDATA", self.sessdata, domain=".bilibili.com")
        self.img_key = ""
        self.sub_key = ""
        self.is_login = False

    def close(self) -> None:
        self.client.close()

    def init_session(self) -> bool:
        """Fetch buvid3/buvid4 anti-412 cookies and nav WBI keys + login check."""
        try:
            spi = self.client.get("https://api.bilibili.com/x/frontend/finger/spi").json()
            if spi.get("code") == 0:
                d = spi.get("data", {})
                if d.get("b_3"):
                    self.client.cookies.set("buvid3", d["b_3"], domain=".bilibili.com")
                if d.get("b_4"):
                    self.client.cookies.set("buvid4", d["b_4"], domain=".bilibili.com")
        except Exception as exc:
            print(f"[BILI] spi fingerprint skipped: {exc}")

        nav = self.client.get("https://api.bilibili.com/x/web-interface/nav").json()
        data = nav.get("data", {}) or {}
        self.is_login = bool(data.get("isLogin"))
        wbi = data.get("wbi_img", {}) or {}
        img_url = wbi.get("img_url", "")
        sub_url = wbi.get("sub_url", "")
        if img_url and sub_url:
            self.img_key = img_url.rsplit("/", 1)[-1].split(".")[0]
            self.sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0]
        return self.is_login

    def list_favorites(self, fid: str, max_pages: int = 5) -> list[dict[str, Any]]:
        medias: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            resp = self.client.get(
                "https://api.bilibili.com/x/v3/fav/resource/list",
                params={"media_id": fid, "pn": page, "ps": 20, "platform": "web"},
            )
            if resp.status_code == 412:
                raise RuntimeError("HTTP_412_RATE_LIMITED")
            payload = resp.json()
            if payload.get("code") != 0:
                raise RuntimeError(f"fav/resource/list error: {payload}")
            data = payload.get("data") or {}
            batch = data.get("medias") or []
            for item in batch:
                # attr == 0 or valid bvid (skip deleted videos with title == '已失效视频')
                if item.get("bvid") and item.get("title") != "已失效视频":
                    medias.append(item)
            if not data.get("has_more"):
                break
            time.sleep(0.8)
        return medias

    def get_video_view(self, bvid: str) -> dict[str, Any]:
        resp = self.client.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
        )
        if resp.status_code == 412:
            raise RuntimeError("HTTP_412_RATE_LIMITED")
        payload = resp.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"view error for {bvid}: {payload}")
        return payload["data"]

    def fetch_subtitles(self, aid: int, cid: int) -> tuple[str | None, list[dict[str, Any]]]:
        if not self.img_key or not self.sub_key:
            return None, []
        signed = sign_wbi({"aid": aid, "cid": cid}, self.img_key, self.sub_key)
        resp = self.client.get("https://api.bilibili.com/x/player/wbi/v2", params=signed)
        if resp.status_code == 412:
            raise RuntimeError("HTTP_412_RATE_LIMITED")
        payload = resp.json()
        if payload.get("code") != 0:
            raise RuntimeError(f"player/wbi/v2 error: {payload}")

        subs = ((payload.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
        valid_subs = [s for s in subs if s.get("subtitle_url")]
        if not valid_subs:
            return None, []

        # Prefer Chinese human subtitle -> Chinese AI subtitle -> English -> first available
        priority = ["zh-CN", "zh-Hans", "ai-zh", "zh-Hant", "zh-HK", "zh-TW", "en-US", "ai-en"]
        chosen = valid_subs[0]
        for lan in priority:
            hit = next((s for s in valid_subs if s.get("lan") == lan), None)
            if hit:
                chosen = hit
                break

        sub_url = str(chosen["subtitle_url"])
        if sub_url.startswith("//"):
            sub_url = "https:" + sub_url
        sub_json = self.client.get(sub_url).json()
        body = sub_json.get("body") or []
        return str(chosen.get("lan_doc") or chosen.get("lan") or "subtitle"), body


def save_bilibili_raw_markdown(
    doc_id: str,
    bvid: str,
    part: int,
    view: dict[str, Any],
    subtitle_lang: str,
    subtitle_body: list[dict[str, Any]],
) -> Path:
    out_dir = RAW_DIR / "bilibili"
    out_dir.mkdir(parents=True, exist_ok=True)

    title = str(view.get("title") or bvid).strip()
    author = str((view.get("owner") or {}).get("name") or "B站UP主").strip()
    pubdate = int(view.get("pubdate") or now_ts())
    duration = int(view.get("duration") or 0)
    desc = str(view.get("desc") or "").strip()
    pub_dt = datetime.fromtimestamp(pubdate, tz=timezone.utc).strftime("%Y-%m-%d")

    pages = view.get("pages") or []
    part_title = ""
    if 1 <= part <= len(pages):
        part_title = str(pages[part - 1].get("part") or "").strip()
        duration = int(pages[part - 1].get("duration") or duration)

    source_url = f"https://www.bilibili.com/video/{bvid}" + (f"?p={part}" if part > 1 else "")
    slug = slugify_filename(title, max_len=36)
    out_path = out_dir / f"{pub_dt}_{bvid}_p{part}_{slug}.raw.md"

    fm = build_frontmatter(
        {
            "doc_id": doc_id,
            "source_type": "bilibili",
            "privacy_level": "default",
            "bvid": bvid,
            "part": part,
            "title": title,
            "part_title": part_title or None,
            "author": author,
            "source_url": source_url,
            "duration_sec": duration,
            "published_at": pubdate,
            "collected_at": now_ts(),
            "transcript_source": f"bilibili_subtitle:{subtitle_lang}",
        }
    )

    lines = [fm, "", f"# {title}", ""]
    if desc:
        lines.extend(["## 视频简介", "", desc, ""])
    lines.extend(["## 原始带时间戳字幕", ""])
    for seg in subtitle_body:
        ts = format_timestamp(float(seg.get("from", 0)))
        txt = str(seg.get("content", "")).strip()
        if txt:
            lines.append(f"- [{ts}] {txt}")
    lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def save_bilibili_asr_markdown(
    doc_id: str,
    bvid: str,
    part: int,
    view: dict[str, Any],
    transcript_text: str,
    audio_size_mb: float,
) -> Path:
    out_dir = RAW_DIR / "bilibili"
    out_dir.mkdir(parents=True, exist_ok=True)

    title = str(view.get("title") or bvid).strip()
    author = str((view.get("owner") or {}).get("name") or "B站UP主").strip()
    pubdate = int(view.get("pubdate") or now_ts())
    duration = int(view.get("duration") or 0)
    desc = str(view.get("desc") or "").strip()
    pub_dt = datetime.fromtimestamp(pubdate, tz=timezone.utc).strftime("%Y-%m-%d")

    pages = view.get("pages") or []
    part_title = ""
    if 1 <= part <= len(pages):
        part_title = str(pages[part - 1].get("part") or "").strip()
        duration = int(pages[part - 1].get("duration") or duration)

    source_url = f"https://www.bilibili.com/video/{bvid}" + (f"?p={part}" if part > 1 else "")
    slug = slugify_filename(title, max_len=36)
    out_path = out_dir / f"{pub_dt}_{bvid}_p{part}_{slug}.raw.md"

    fm = build_frontmatter(
        {
            "doc_id": doc_id,
            "source_type": "bilibili",
            "privacy_level": "default",
            "bvid": bvid,
            "part": part,
            "title": title,
            "part_title": part_title or None,
            "author": author,
            "source_url": source_url,
            "duration_sec": duration,
            "published_at": pubdate,
            "collected_at": now_ts(),
            "transcript_source": f"siliconflow:{SILICONFLOW_ASR_MODEL}",
            "audio_size_mb": round(audio_size_mb, 2),
        }
    )

    lines = [fm, "", f"# {title}", ""]
    if desc:
        lines.extend(["## 视频简介", "", desc, ""])
    lines.extend([f"## 语音转写原文（{SILICONFLOW_ASR_MODEL}）", "", transcript_text.strip(), ""])

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def process_single_bili_video(
    bili: BiliClient,
    bvid: str,
    part: int,
    manifest: dict[str, Any],
) -> tuple[str, str]:
    doc_id = f"bili_{bvid}_p{part}"
    existing = manifest["items"].get(doc_id)
    if existing and existing.get("status") in {"raw", "cleaned", "indexed", "too_long_skip"}:
        return "duplicate", doc_id

    try:
        view = bili.get_video_view(bvid)
    except RuntimeError as exc:
        if "412" in str(exc):
            manifest["items"][doc_id] = {
                "doc_id": doc_id,
                "source_type": "bilibili",
                "bvid": bvid,
                "part": part,
                "url": f"https://www.bilibili.com/video/{bvid}",
                "status": "need_local",
                "error": str(exc),
                "updated_at": now_ts(),
            }
            return "need_local", doc_id
        raise

    aid = int(view["aid"])
    pages = view.get("pages") or []
    if 1 <= part <= len(pages):
        cid = int(pages[part - 1]["cid"])
        duration = int(pages[part - 1].get("duration") or view.get("duration") or 0)
    else:
        cid = int(view["cid"])
        duration = int(view.get("duration") or 0)

    title = str(view.get("title") or bvid).strip()
    author = str((view.get("owner") or {}).get("name") or "").strip()
    source_url = f"https://www.bilibili.com/video/{bvid}" + (f"?p={part}" if part > 1 else "")

    # If cookie is missing/expired, save metadata as pending_subtitle without losing the video
    if not bili.is_login:
        manifest["items"][doc_id] = {
            "doc_id": doc_id,
            "source_type": "bilibili",
            "bvid": bvid,
            "part": part,
            "aid": aid,
            "cid": cid,
            "title": title,
            "author": author,
            "duration_sec": duration,
            "url": source_url,
            "status": "pending_subtitle",
            "error": "bili_cookie_missing_or_expired",
            "updated_at": now_ts(),
        }
        return "pending_subtitle", doc_id

    try:
        sub_lang, sub_body = bili.fetch_subtitles(aid, cid)
    except RuntimeError as exc:
        if "412" in str(exc):
            manifest["items"][doc_id] = {
                "doc_id": doc_id,
                "source_type": "bilibili",
                "bvid": bvid,
                "part": part,
                "aid": aid,
                "cid": cid,
                "title": title,
                "author": author,
                "duration_sec": duration,
                "url": source_url,
                "status": "need_local",
                "error": str(exc),
                "updated_at": now_ts(),
            }
            return "need_local", doc_id
        raise

    if sub_body and sub_lang:
        out_path = save_bilibili_raw_markdown(doc_id, bvid, part, view, sub_lang, sub_body)
        rel_path = out_path.relative_to(RAW_DIR.parent).as_posix()
        manifest["items"][doc_id] = {
            "doc_id": doc_id,
            "source_type": "bilibili",
            "bvid": bvid,
            "part": part,
            "aid": aid,
            "cid": cid,
            "title": title,
            "author": author,
            "duration_sec": duration,
            "url": source_url,
            "raw_path": rel_path,
            "transcript_source": f"subtitle:{sub_lang}",
            "status": "raw",
            "updated_at": now_ts(),
        }
        return "saved", doc_id

    # No subtitles found -> enforce 60-minute guardrail
    if duration > MAX_ASR_DURATION_SEC:
        manifest["items"][doc_id] = {
            "doc_id": doc_id,
            "source_type": "bilibili",
            "bvid": bvid,
            "part": part,
            "title": title,
            "author": author,
            "duration_sec": duration,
            "url": source_url,
            "status": "too_long_skip",
            "error": f"no_subtitle_and_duration_{duration}s_gt_3600s",
            "updated_at": now_ts(),
        }
        return "too_long_skip", doc_id

    # Phase 3: Free cloud ASR via SiliconFlow FunAudioLLM/SenseVoiceSmall (<= 60 min)
    sf_key = os.environ.get("SILICONFLOW_API_KEY", "").strip()
    if sf_key and not sf_key.startswith("your_"):
        try:
            transcript_text, audio_mb = transcribe_bilibili_video(
                bili_client=bili,
                bvid=bvid,
                cid=cid,
                part=part,
                sign_wbi_fn=sign_wbi,
                api_key=sf_key,
            )
            out_path = save_bilibili_asr_markdown(
                doc_id, bvid, part, view, transcript_text, audio_mb
            )
            rel_path = out_path.relative_to(RAW_DIR.parent).as_posix()
            manifest["items"][doc_id] = {
                "doc_id": doc_id,
                "source_type": "bilibili",
                "bvid": bvid,
                "part": part,
                "aid": aid,
                "cid": cid,
                "title": title,
                "author": author,
                "duration_sec": duration,
                "url": source_url,
                "raw_path": rel_path,
                "transcript_source": f"siliconflow:{SILICONFLOW_ASR_MODEL}",
                "status": "raw",
                "updated_at": now_ts(),
            }
            return "saved_asr", doc_id
        except Exception as exc:
            err_str = str(exc)
            print(f"  [ASR ERROR] {bvid}: {err_str}")
            # If audio download was blocked by Bilibili (e.g. overseas cloud IP 412/403), degrade to need_local
            if any(k in err_str for k in ("412", "403", "AUDIO_BLOCKED", "audio_download_failed")):
                manifest["items"][doc_id] = {
                    "doc_id": doc_id,
                    "source_type": "bilibili",
                    "bvid": bvid,
                    "part": part,
                    "aid": aid,
                    "cid": cid,
                    "title": title,
                    "author": author,
                    "duration_sec": duration,
                    "url": source_url,
                    "status": "need_local",
                    "error": f"asr_audio_blocked:{err_str[:200]}",
                    "updated_at": now_ts(),
                }
                return "need_local", doc_id
            manifest["items"][doc_id] = {
                "doc_id": doc_id,
                "source_type": "bilibili",
                "bvid": bvid,
                "part": part,
                "aid": aid,
                "cid": cid,
                "title": title,
                "author": author,
                "duration_sec": duration,
                "url": source_url,
                "status": "needs_asr",
                "error": err_str[:240],
                "updated_at": now_ts(),
            }
            return "needs_asr", doc_id

    manifest["items"][doc_id] = {
        "doc_id": doc_id,
        "source_type": "bilibili",
        "bvid": bvid,
        "part": part,
        "aid": aid,
        "cid": cid,
        "title": title,
        "author": author,
        "duration_sec": duration,
        "url": source_url,
        "status": "needs_asr",
        "updated_at": now_ts(),
    }
    return "needs_asr", doc_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect Bilibili favorites/links into 01_raw/bilibili/")
    parser.add_argument("--bvid", help="Directly test collecting a single Bilibili video (e.g. BV1xxx)")
    parser.add_argument("--part", type=int, default=1, help="Part number for --bvid (default: 1)")
    parser.add_argument("--no-alerts", action="store_true", help="Do not push alerts to Worker KV")
    args = parser.parse_args()

    load_dotenv()
    fid = os.environ.get("BILI_FAV_FID", "").strip()
    sessdata = os.environ.get("BILI_SESSDATA", "").strip()
    manifest = load_manifest()
    worker = get_alert_client()

    bili = BiliClient(sessdata=sessdata)
    try:
        is_login = bili.init_session()
        print(f"[BILI] Session initialized: is_login={is_login}, wbi_ready={bool(bili.img_key)}")

        if not args.no_alerts and worker.enabled:
            if not is_login:
                worker.set_alert(
                    "bili_cookie_expired",
                    "B 站 SESSDATA Cookie 未配置或已过期，无法拉取 AI 字幕（公开收藏夹视频列表仍会照常记录）。请在浏览器重新复制 SESSDATA 并更新本地 .env 与云端定时任务密钥（GitHub Secret / CNB 密钥仓库）。",
                    severity="warning",
                )
            else:
                worker.clear_alert("bili_cookie_expired")

        if args.bvid:
            status, doc_id = process_single_bili_video(bili, args.bvid, args.part, manifest)
            save_manifest(manifest)
            print(f"[DIRECT] {doc_id} -> {status}")
            return 0

        targets: list[tuple[str, int]] = []
        seen_targets: set[tuple[str, int]] = set()

        # 1. Re-try previously pending_subtitle (if login healthy) or needs_asr (if SILICONFLOW_API_KEY set)
        sf_ready = bool(os.environ.get("SILICONFLOW_API_KEY", "").strip()) and not os.environ.get(
            "SILICONFLOW_API_KEY", ""
        ).strip().startswith("your_")
        for item in list(manifest["items"].values()):
            if item.get("source_type") != "bilibili":
                continue
            st = item.get("status")
            if (st == "pending_subtitle" and is_login) or (st == "needs_asr" and sf_ready):
                bv = item.get("bvid")
                pt = int(item.get("part", 1))
                if bv and (bv, pt) not in seen_targets:
                    targets.append((bv, pt))
                    seen_targets.add((bv, pt))

        # 2. Consume any Bilibili URLs forwarded via mobile /inbox
        inbox_bili_keys = [
            k for k, v in manifest["items"].items()
            if v.get("status") == "pending_bili_url"
        ]
        for k in inbox_bili_keys:
            url = manifest["items"][k].get("url", "")
            bv, pt = extract_bvid_and_part(url, bili.client)
            if bv and (bv, pt) not in seen_targets:
                targets.append((bv, pt))
                seen_targets.add((bv, pt))
            del manifest["items"][k]

        # 3. Scan public favorites folder (one-way trigger)
        if fid and not fid.startswith("your_") and fid.isdigit():
            fav_items = bili.list_favorites(fid)
            print(f"[BILI] Public favorites fid={fid} has {len(fav_items)} valid video(s)")
            for media in fav_items:
                bv = media["bvid"]
                doc_id = f"bili_{bv}_p1"
                existing = manifest["items"].get(doc_id)
                if existing and existing.get("status") in {"raw", "cleaned", "indexed", "too_long_skip", "needs_asr"}:
                    continue
                if (bv, 1) not in seen_targets:
                    targets.append((bv, 1))
                    seen_targets.add((bv, 1))
        elif fid and not fid.startswith("your_"):
            print(f"[BILI WARN] Ignoring non-numeric BILI_FAV_FID={fid!r} (expected numeric folder id).")

        stats: dict[str, int] = {}
        too_long_titles: list[str] = []

        for bv, pt in targets:
            print(f"- Processing Bilibili {bv} (p={pt})")
            status, doc_id = process_single_bili_video(bili, bv, pt, manifest)
            stats[status] = stats.get(status, 0) + 1
            print(f"  -> {doc_id}: {status}")
            if status == "too_long_skip":
                too_long_titles.append(manifest["items"][doc_id].get("title", bv))
            time.sleep(1.2)

        save_manifest(manifest)

        if not args.no_alerts and worker.enabled:
            if too_long_titles:
                worker.set_alert(
                    "bili_too_long_skipped",
                    f"检测到 {len(too_long_titles)} 个超过 60 分钟且无字幕的 B 站视频已按护栏跳过：{'; '.join(too_long_titles[:3])}",
                    severity="info",
                )
            sync_operational_alerts(manifest, worker)

        print(f"[BILI DONE] processed={len(targets)}, stats={stats}")
        return 0
    finally:
        bili.close()


if __name__ == "__main__":
    raise SystemExit(main())
