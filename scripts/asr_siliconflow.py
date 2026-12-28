#!/usr/bin/env python3
"""Free cloud ASR for subtitle-less Bilibili videos (<= 60 min) via SiliconFlow SenseVoiceSmall.

Guarantees:
- Audio is downloaded ONLY inside tempfile.TemporaryDirectory() and deleted immediately after ASR.
- Never writes binary audio into the Git repository.
- Primary audio pull uses Bilibili's official DASH audio-only stream (.m4a) with WBI signing
  (zero external ffmpeg/yt-dlp required on Windows / lightweight laptops).
- Falls back to yt-dlp if DASH audio stream is unavailable.
- If audio exceeds 48 MB and ffmpeg is available (e.g. GitHub Actions ubuntu-latest),
  compresses to mono 48kbps mp3 before upload.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx

SILICONFLOW_ASR_URL = "https://api.siliconflow.cn/v1/audio/transcriptions"
SILICONFLOW_ASR_MODEL = "FunAudioLLM/SenseVoiceSmall"
MAX_UPLOAD_BYTES = 48 * 1024 * 1024  # keep safety headroom below 50 MB limit

# SenseVoice rich-text inline markers such as <|en|>, <|NEUTRAL|>, <|Speech|>, <|withitn|>
SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]+\|>")


def clean_sensevoice_text(raw_text: str) -> str:
    cleaned = SENSEVOICE_TAG_RE.sub("", raw_text or "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _download_dash_audio(
    bili_client: Any,
    bvid: str,
    cid: int,
    sign_wbi_fn: Any,
    dest_dir: Path,
) -> Path:
    """Fetch lowest-bandwidth pure-audio DASH stream (.m4a) via Bilibili /x/player/wbi/playurl."""
    params = {
        "bvid": bvid,
        "cid": cid,
        "fnval": 16,  # DASH format
        "fnver": 0,
        "fourk": 0,
    }
    signed = (
        sign_wbi_fn(params, bili_client.img_key, bili_client.sub_key)
        if bili_client.img_key and bili_client.sub_key
        else params
    )
    resp = bili_client.client.get(
        "https://api.bilibili.com/x/player/wbi/playurl",
        params=signed,
    )
    if resp.status_code == 412:
        raise RuntimeError("HTTP_412_RATE_LIMITED")
    payload = resp.json()
    if payload.get("code") != 0:
        raise RuntimeError(f"playurl_error:{payload.get('code')}:{payload.get('message')}")

    dash = (payload.get("data") or {}).get("dash") or {}
    audio_tracks = dash.get("audio") or []
    if not audio_tracks:
        raise RuntimeError("no_dash_audio_tracks")

    # Sort by bandwidth ascending so 60-min audio stays small (~20-35 MB)
    audio_tracks = sorted(audio_tracks, key=lambda t: int(t.get("bandwidth") or 999999999))
    chosen = audio_tracks[0]
    candidate_urls: list[str] = []
    for k in ("baseUrl", "base_url"):
        if chosen.get(k):
            candidate_urls.append(str(chosen[k]))
    for k in ("backupUrl", "backup_url"):
        for u in chosen.get(k) or []:
            if u:
                candidate_urls.append(str(u))

    if not candidate_urls:
        raise RuntimeError("no_dash_audio_url")

    out_path = dest_dir / f"{bvid}.m4a"
    last_err: Exception | None = None
    for audio_url in candidate_urls:
        try:
            with bili_client.client.stream("GET", audio_url, timeout=120) as stream:
                if stream.status_code in (403, 412):
                    raise RuntimeError(f"HTTP_{stream.status_code}_AUDIO_BLOCKED")
                stream.raise_for_status()
                with out_path.open("wb") as fh:
                    for chunk in stream.iter_bytes(chunk_size=131072):
                        fh.write(chunk)
            if out_path.exists() and out_path.stat().st_size > 1024:
                return out_path
        except Exception as exc:
            last_err = exc
            if out_path.exists():
                out_path.unlink()

    raise RuntimeError(f"dash_audio_download_failed:{last_err}")


def _download_via_ytdlp(bvid: str, part: int, sessdata: str, dest_dir: Path) -> Path:
    """Fallback audio downloader using yt-dlp (if installed)."""
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:
        raise RuntimeError("yt_dlp_not_installed") from exc

    video_url = f"https://www.bilibili.com/video/{bvid}" + (f"?p={part}" if part > 1 else "")
    headers = {"Referer": "https://www.bilibili.com/"}
    if sessdata:
        headers["Cookie"] = f"SESSDATA={sessdata}"

    out_tmpl = str(dest_dir / f"{bvid}.%(ext)s")
    ydl_opts = {
        "format": "worstaudio[ext=m4a]/bestaudio[ext=m4a]/worstaudio/bestaudio",
        "outtmpl": out_tmpl,
        "http_headers": headers,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([video_url])

    files = [p for p in dest_dir.iterdir() if p.is_file() and p.stat().st_size > 1024]
    if not files:
        raise RuntimeError("yt_dlp_no_audio_output")
    return files[0]


def _maybe_compress_audio(audio_path: Path, dest_dir: Path) -> Path:
    size = audio_path.stat().st_size
    if size <= MAX_UPLOAD_BYTES:
        return audio_path

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError(
            f"audio_too_large_no_ffmpeg:{size / (1024 * 1024):.1f}MB_gt_48MB"
        )

    mp3_path = dest_dir / f"{audio_path.stem}_compressed.mp3"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(audio_path),
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "48k",
        str(mp3_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not mp3_path.exists():
        raise RuntimeError(f"ffmpeg_compress_failed:{proc.stderr[:200]}")

    if mp3_path.stat().st_size > MAX_UPLOAD_BYTES:
        raise RuntimeError(
            f"compressed_audio_still_too_large:{mp3_path.stat().st_size / (1024 * 1024):.1f}MB"
        )
    return mp3_path


def upload_to_siliconflow_asr(audio_path: Path, api_key: str) -> str:
    ext = audio_path.suffix.lower()
    mime_map = {
        ".m4a": "audio/mp4",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".flac": "audio/flac",
        ".webm": "audio/webm",
    }
    mime = mime_map.get(ext, "application/octet-stream")

    with audio_path.open("rb") as fh:
        files = {"file": (audio_path.name, fh, mime)}
        data = {"model": SILICONFLOW_ASR_MODEL}
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        }
        with httpx.Client(timeout=240.0) as client:
            resp = client.post(SILICONFLOW_ASR_URL, headers=headers, data=data, files=files)
            if resp.status_code != 200:
                raise RuntimeError(f"siliconflow_asr_http_{resp.status_code}:{resp.text[:300]}")
            payload = resp.json()

    text = clean_sensevoice_text(str(payload.get("text") or ""))
    if not text:
        raise RuntimeError(f"siliconflow_asr_empty_text:{payload}")
    return text


def transcribe_bilibili_video(
    bili_client: Any,
    bvid: str,
    cid: int,
    part: int,
    sign_wbi_fn: Any,
    api_key: str | None = None,
) -> tuple[str, float]:
    """Download Bilibili audio into an OS temp dir, transcribe via SiliconFlow, auto-delete audio.

    Returns:
        (transcript_text, audio_size_mb)
    """
    key = (api_key or os.environ.get("SILICONFLOW_API_KEY", "")).strip()
    if not key or key.startswith("your_"):
        raise RuntimeError("SILICONFLOW_API_KEY_MISSING")

    with tempfile.TemporaryDirectory(prefix="sbm_asr_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        audio_path: Path | None = None

        try:
            audio_path = _download_dash_audio(bili_client, bvid, cid, sign_wbi_fn, tmp_dir)
        except Exception as dash_err:
            print(f"  [ASR] DASH audio pull failed ({dash_err}), trying yt-dlp fallback ...")
            try:
                audio_path = _download_via_ytdlp(bvid, part, bili_client.sessdata, tmp_dir)
            except Exception as ytdlp_err:
                raise RuntimeError(f"audio_download_failed:dash={dash_err}|ytdlp={ytdlp_err}") from ytdlp_err

        upload_path = _maybe_compress_audio(audio_path, tmp_dir)
        size_mb = upload_path.stat().st_size / (1024 * 1024)
        print(f"  [ASR] Uploading {upload_path.name} ({size_mb:.2f} MB) to SiliconFlow {SILICONFLOW_ASR_MODEL} ...")
        transcript = upload_to_siliconflow_asr(upload_path, key)
        return transcript, size_mb
