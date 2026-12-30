#!/usr/bin/env python3
"""Daily-ZPD <-> Email bidirectional bridge helper (zero credentials touched).

All Gmail API calls are executed directly via the official `gmail` CLI (or your own mailer).
This script handles deterministic, idempotent local operations:
  1. check-gate            : Stop polling immediately if today was already answered in chat session or via email
  2. render-article        : Render Markdown Daily-ZPD article -> mobile-first inline HTML + archive .md
  3. render-reply          : Render Markdown grading/feedback -> matching mobile-first inline HTML card
  4. record-sent           : Track bot-sent messageId & threadId in state/zpd_mail/state.json (anti-loop)
  5. find-pending          : Diff search JSON against tracked threads & bot IDs (blocks stranger threads)
  6. parse-reply           : Enforce sender allowlist & strip quoted email history cleanly
  7. mark-processed        : Record graded user messageId + bot reply messageId
  8. mark-session-answered : Mark a date answered (e.g., detected via cross-device second-brain memory)

Optional `.env` variables:
  - ZPD_ALLOW_SENDER : Your own email address allowed to submit answers (e.g. you@gmail.com)
  - ZPD_SESSION_ID   : Optional Antigravity ZPD conversation ID for automatic session-state linkage
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from common import load_dotenv
from render_zpd_email import FONT_STACK, MONO_STACK, render_blocks, render_zpd_article_html

REPO_ROOT = Path(__file__).resolve().parent.parent
ZPD_MAIL_DIR = REPO_ROOT / "state" / "zpd_mail"
ARTICLES_DIR = ZPD_MAIL_DIR / "articles"
TMP_DIR = ZPD_MAIL_DIR / "tmp"
STATE_PATH = ZPD_MAIL_DIR / "state.json"

LOCAL_TZ = timezone(timedelta(hours=8))  # Asia/Shanghai & Asia/Singapore (UTC+8)
ANTIGRAVITY_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"


def today_local() -> str:
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")


def read_text_auto(path: Path) -> str:
    """Read text transparently across UTF-8, UTF-8-BOM, UTF-16 (Windows PowerShell `>`), and GBK."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_state() -> dict[str, Any]:
    load_dotenv()
    default_sid = os.environ.get("ZPD_SESSION_ID", "").strip()
    if not STATE_PATH.exists():
        return {"version": 1, "zpd_session_id": default_sid, "session_answered_dates": {}, "threads": {}}
    data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    data.setdefault("version", 1)
    if not data.get("zpd_session_id") and default_sid:
        data["zpd_session_id"] = default_sid
    data.setdefault("zpd_session_id", "")
    data.setdefault("session_answered_dates", {})
    data.setdefault("threads", {})
    return data


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def _parse_iso_to_local_date(ts_str: str) -> str:
    if not ts_str:
        return ""
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        return dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d")
    except Exception:
        return ts_str[:10]


def detect_session_answer(session_id: str, target_date: str) -> tuple[bool, str]:
    """Inspect local Antigravity ZPD session transcript.jsonl to detect in-session user answers."""
    if not session_id:
        return False, "no_session_id"
    transcript = ANTIGRAVITY_BRAIN_DIR / session_id / ".system_generated" / "logs" / "transcript.jsonl"
    if not transcript.exists():
        return False, f"transcript_not_found:{transcript}"

    def is_scheduled_article_prompt(text: str) -> bool:
        return ("请先调用 second-brain" in text and "最近发展区" in text) or (
            "为我撰写今天的新文章" in text
        )

    saw_today_article_prompt = False
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("type") != "USER_INPUT":
            continue
        created_date = _parse_iso_to_local_date(str(rec.get("created_at") or ""))
        content = str(rec.get("content") or "")
        if created_date != target_date:
            continue
        if is_scheduled_article_prompt(content):
            saw_today_article_prompt = True
            continue
        if saw_today_article_prompt and content.strip():
            m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", content, flags=re.DOTALL)
            clean_txt = (m.group(1) if m else content).strip()
            has_answer_cue = bool(
                re.search(
                    r"(Q1|Q2|Q3|问题\s*[123]|第[一二三]题|回答|答案|^[123][.、，:：])",
                    clean_txt,
                    flags=re.IGNORECASE | re.MULTILINE,
                )
            )
            if has_answer_cue or len(clean_txt) >= 40:
                preview = clean_txt.replace("\n", " ")[:80]
                return True, f"session_user_reply_at_{rec.get('created_at')}: {preview}"

    return False, "no_session_reply_yet"


def render_reply_html(md_text: str, *, date_str: str, title: str = "") -> str:
    """Render grading & mastery feedback Markdown into a crisp mobile-first HTML reply card."""
    lines = md_text.replace("\r\n", "\n").splitlines()
    body_html = render_blocks(lines, section_mode="body")
    subtitle = f" · {html.escape(title)}" if title else ""

    return (
        f'<div style="margin:0;padding:8px 6px;background:#f1f5f9;font-family:{FONT_STACK};'
        f'-webkit-font-smoothing:antialiased;">'
        '<div style="max-width:680px;margin:0 auto;">'
        '<div style="padding:16px 18px;background:#1e3a8a;border-radius:12px 12px 0 0;">'
        f'<div style="font-size:11.5px;font-weight:700;letter-spacing:1.1px;color:#93c5fd;'
        f'text-transform:uppercase;margin-bottom:5px;">DAILY ZPD 批改与掌握度反馈 · {html.escape(date_str)}</div>'
        f'<div style="font-size:17px;line-height:1.4;font-weight:700;color:#ffffff;">'
        f'回答点评与认知纠偏{subtitle}</div>'
        "</div>"
        '<div style="padding:18px 16px 16px 16px;background:#ffffff;'
        'border:1px solid #e2e8f0;border-top:none;border-radius:0 0 12px 12px;">'
        f"{body_html}"
        '<div style="margin-top:18px;padding-top:12px;border-top:1px solid #e2e8f0;'
        'font-size:12px;line-height:1.6;color:#94a3b8;">'
        '掌握度反馈已同步写入你的 <strong style="color:#64748b;">second-brain</strong>（<code>project:daily-zpd</code>），'
        '可继续直接回复追问。<br />'
        f'<span style="font-family:{MONO_STACK};font-size:11px;color:#cbd5e1;">'
        f'[Daily-ZPD-BOT | role:reply | date:{html.escape(date_str)}]</span>'
        "</div></div></div></div>"
    )


def strip_email_quotes(raw_text: str) -> str:
    """Extract only the user's fresh reply text, stripping Gmail/QQ/Apple Mail quoted history."""
    text = raw_text.replace("\r\n", "\n")

    if text.startswith("--- Message ") or re.match(r"^(From|Subject|Date|To):", text):
        parts = re.split(r"\n---\n", text, maxsplit=1)
        if len(parts) == 2:
            text = parts[1]

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^.{1,120}\s于\s*\d{4}年\d{1,2}月\d{1,2}日.*写道[：:]\s*$", s):
            break
        if re.match(r"^-{3,}\s*(原始邮件|Original Message)\s*-{3,}$", s, flags=re.IGNORECASE):
            break
        if re.match(r"^On\s+.{6,100}\s+wrote:\s*$", s, flags=re.IGNORECASE):
            break
        if re.match(r"^From:\s+.+@.+", s) and cleaned_lines:
            break
        if s.startswith(">"):
            continue
        if "[Daily-ZPD-BOT |" in s:
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines).strip()
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result


def parse_send_output(text: str) -> tuple[str, str]:
    m = re.search(r"ID=([A-Za-z0-9_-]+)\s+Thread=([A-Za-z0-9_-]+)", text)
    if not m:
        raise ValueError(f"Could not parse ID/Thread from: {text!r}")
    return m.group(1), m.group(2)


def cmd_render_article(args: argparse.Namespace) -> int:
    today = args.date or today_local()
    md_path = Path(args.input)
    md_text = read_text_auto(md_path)

    ARTICLES_DIR.mkdir(parents=True, exist_ok=True)
    archive_md = ARTICLES_DIR / f"{today}.md"
    archive_md.write_text(md_text, encoding="utf-8")

    title, html_out = render_zpd_article_html(md_text, date_str=today)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    out_html = Path(args.output) if args.output else (TMP_DIR / f"article_{today}.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_out, encoding="utf-8")

    safe_title = re.sub(r'["%&|<>]', "", title).strip()
    subject = f"[Daily-ZPD {today}] {safe_title}"

    print(
        json.dumps(
            {
                "ok": True,
                "date": today,
                "title": title,
                "subject": subject,
                "archive_md": archive_md.as_posix(),
                "html_path": out_html.as_posix(),
                "html_bytes": len(html_out.encode("utf-8")),
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_render_reply(args: argparse.Namespace) -> int:
    date_str = args.date or today_local()
    md_text = read_text_auto(Path(args.input))
    html_out = render_reply_html(md_text, date_str=date_str, title=args.title or "")

    TMP_DIR.mkdir(parents=True, exist_ok=True)
    out_html = Path(args.output) if args.output else (TMP_DIR / f"reply_{date_str}_{int(time.time())}.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(html_out, encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "date": date_str,
                "html_path": out_html.as_posix(),
                "html_bytes": len(html_out.encode("utf-8")),
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_record_sent(args: argparse.Namespace) -> int:
    msg_id = args.message_id
    thread_id = args.thread_id
    if args.from_send_output:
        msg_id, thread_id = parse_send_output(args.from_send_output)
    if not msg_id or not thread_id:
        print("ERROR: --message-id and --thread-id (or --from-send-output) are required", file=sys.stderr)
        return 1

    state = load_state()
    if args.session_id:
        state["zpd_session_id"] = args.session_id
    entry = state["threads"].setdefault(
        thread_id,
        {
            "thread_id": thread_id,
            "date": args.date or today_local(),
            "title": args.title or "",
            "article_md": args.article_md or "",
            "bot_sent_message_ids": [],
            "processed_user_message_ids": [],
            "created_at": int(time.time()),
        },
    )
    if args.date:
        entry["date"] = args.date
    if args.title:
        entry["title"] = args.title
    if args.article_md:
        entry["article_md"] = Path(args.article_md).as_posix()
    if msg_id not in entry["bot_sent_message_ids"]:
        entry["bot_sent_message_ids"].append(msg_id)
    entry["updated_at"] = int(time.time())

    save_state(state)
    print(json.dumps({"ok": True, "thread_id": thread_id, "recorded_bot_msg_id": msg_id}, ensure_ascii=False))
    return 0


def cmd_check_gate(args: argparse.Namespace) -> int:
    """Fast pre-poll gate: stop polling immediately if today was already answered in session or via email."""
    target_date = args.date or today_local()
    state = load_state()
    session_id = args.session_id or state.get("zpd_session_id") or ""

    existing_flag = state.get("session_answered_dates", {}).get(target_date)
    if existing_flag:
        print(
            json.dumps(
                {
                    "ok": True,
                    "date": target_date,
                    "should_poll": False,
                    "reason": "already_marked_session_answered",
                    "detail": existing_flag,
                },
                ensure_ascii=False,
            )
        )
        return 0

    for tid, tinfo in state.get("threads", {}).items():
        if tinfo.get("date") == target_date and tinfo.get("processed_user_message_ids"):
            print(
                json.dumps(
                    {
                        "ok": True,
                        "date": target_date,
                        "should_poll": False,
                        "reason": "already_answered_via_email",
                        "thread_id": tid,
                        "processed_user_message_ids": tinfo["processed_user_message_ids"],
                    },
                    ensure_ascii=False,
                )
            )
            return 0

    answered, detail = detect_session_answer(session_id, target_date)
    if answered:
        if not args.dry_run:
            state.setdefault("session_answered_dates", {})[target_date] = {
                "source": "local_session_transcript",
                "session_id": session_id,
                "detail": detail,
                "recorded_at": int(time.time()),
            }
            save_state(state)
        print(
            json.dumps(
                {
                    "ok": True,
                    "date": target_date,
                    "should_poll": False,
                    "reason": "answered_in_session",
                    "session_id": session_id,
                    "detail": detail,
                },
                ensure_ascii=False,
            )
        )
        return 0

    tracked_for_date = [tid for tid, t in state.get("threads", {}).items() if t.get("date") == target_date]
    print(
        json.dumps(
            {
                "ok": True,
                "date": target_date,
                "should_poll": True,
                "reason": "awaiting_user_reply",
                "session_id": session_id,
                "tracked_threads_today": tracked_for_date,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_mark_session_answered(args: argparse.Namespace) -> int:
    target_date = args.date or today_local()
    state = load_state()
    state.setdefault("session_answered_dates", {})[target_date] = {
        "source": args.source or "second-brain",
        "detail": args.detail or "detected mastery feedback in second-brain",
        "recorded_at": int(time.time()),
    }
    save_state(state)
    print(json.dumps({"ok": True, "date": target_date, "marked_session_answered": True}, ensure_ascii=False))
    return 0


def cmd_find_pending(args: argparse.Namespace) -> int:
    raw = read_text_auto(Path(args.search_json)).strip()
    if not raw or raw == "null":
        messages: list[dict[str, Any]] = []
    else:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            messages = parsed
        elif isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
            messages = parsed["messages"]
        else:
            messages = []

    state = load_state()
    tracked_threads: dict[str, dict[str, Any]] = state.get("threads", {})
    answered_dates = set(state.get("session_answered_dates", {}).keys())
    pending: list[dict[str, Any]] = []

    for msg in messages:
        mid = str(msg.get("id") or "").strip()
        tid = str(msg.get("threadId") or "").strip()
        if not mid or not tid:
            continue
        tinfo = tracked_threads.get(tid)
        if not tinfo:
            continue
        if tinfo.get("date") in answered_dates:
            continue
        bot_ids = set(tinfo.get("bot_sent_message_ids") or [])
        done_ids = set(tinfo.get("processed_user_message_ids") or [])
        if mid in bot_ids or mid in done_ids:
            continue
        pending.append(
            {
                "message_id": mid,
                "thread_id": tid,
                "date": tinfo.get("date", ""),
                "title": tinfo.get("title", ""),
                "article_md": tinfo.get("article_md", ""),
            }
        )

    pending.reverse()
    print(json.dumps({"ok": True, "pending_count": len(pending), "pending": pending}, ensure_ascii=False, indent=2))
    return 0


def cmd_parse_reply(args: argparse.Namespace) -> int:
    load_dotenv()
    raw = read_text_auto(Path(args.input))
    allow_sender = (args.allow_sender or os.environ.get("ZPD_ALLOW_SENDER", "")).strip()
    if allow_sender:
        from_match = re.search(r"^From:\s*(.+)$", raw, flags=re.MULTILINE | re.IGNORECASE)
        if from_match and allow_sender.lower() not in from_match.group(1).lower():
            print(
                json.dumps(
                    {
                        "ok": False,
                        "blocked": True,
                        "reason": f"Sender mismatch: {from_match.group(1).strip()}",
                    },
                    ensure_ascii=False,
                )
            )
            return 2

    cleaned = strip_email_quotes(raw)
    print(json.dumps({"ok": True, "reply_text": cleaned, "char_count": len(cleaned)}, ensure_ascii=False, indent=2))
    return 0


def cmd_mark_processed(args: argparse.Namespace) -> int:
    state = load_state()
    tinfo = state["threads"].get(args.thread_id)
    if not tinfo:
        print(f"ERROR: Unknown thread_id={args.thread_id}", file=sys.stderr)
        return 1

    if args.user_msg_id and args.user_msg_id not in tinfo["processed_user_message_ids"]:
        tinfo["processed_user_message_ids"].append(args.user_msg_id)
    if args.bot_reply_id and args.bot_reply_id not in tinfo["bot_sent_message_ids"]:
        tinfo["bot_sent_message_ids"].append(args.bot_reply_id)
    tinfo["updated_at"] = int(time.time())
    save_state(state)
    print(
        json.dumps(
            {
                "ok": True,
                "thread_id": args.thread_id,
                "processed_user_msg_id": args.user_msg_id,
                "recorded_bot_reply_id": args.bot_reply_id or "",
            },
            ensure_ascii=False,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily-ZPD email bridge utility")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ra = sub.add_parser("render-article")
    p_ra.add_argument("--input", required=True)
    p_ra.add_argument("--output", default="")
    p_ra.add_argument("--date", default="")
    p_ra.set_defaults(func=cmd_render_article)

    p_rr = sub.add_parser("render-reply")
    p_rr.add_argument("--input", required=True)
    p_rr.add_argument("--output", default="")
    p_rr.add_argument("--date", default="")
    p_rr.add_argument("--title", default="")
    p_rr.set_defaults(func=cmd_render_reply)

    p_rs = sub.add_parser("record-sent")
    p_rs.add_argument("--message-id", default="")
    p_rs.add_argument("--thread-id", default="")
    p_rs.add_argument("--from-send-output", default="")
    p_rs.add_argument("--date", default="")
    p_rs.add_argument("--title", default="")
    p_rs.add_argument("--article-md", default="")
    p_rs.add_argument("--session-id", default="")
    p_rs.set_defaults(func=cmd_record_sent)

    p_cg = sub.add_parser("check-gate")
    p_cg.add_argument("--date", default="")
    p_cg.add_argument("--session-id", default="")
    p_cg.add_argument("--dry-run", action="store_true")
    p_cg.set_defaults(func=cmd_check_gate)

    p_ms = sub.add_parser("mark-session-answered")
    p_ms.add_argument("--date", default="")
    p_ms.add_argument("--source", default="second-brain")
    p_ms.add_argument("--detail", default="")
    p_ms.set_defaults(func=cmd_mark_session_answered)

    p_fp = sub.add_parser("find-pending")
    p_fp.add_argument("--search-json", required=True)
    p_fp.set_defaults(func=cmd_find_pending)

    p_pr = sub.add_parser("parse-reply")
    p_pr.add_argument("--input", required=True)
    p_pr.add_argument("--allow-sender", default="")
    p_pr.set_defaults(func=cmd_parse_reply)

    p_mp = sub.add_parser("mark-processed")
    p_mp.add_argument("--thread-id", required=True)
    p_mp.add_argument("--user-msg-id", required=True)
    p_mp.add_argument("--bot-reply-id", default="")
    p_mp.set_defaults(func=cmd_mark_processed)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
