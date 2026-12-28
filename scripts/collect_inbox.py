#!/usr/bin/env python3
"""Consume inbox queues from BOTH GitHub Issues (label: inbox) and Cloudflare Worker (/inbox).

- GitHub Issues channel works seamlessly under proxy smart-routing (api.github.com) at $0.
- Worker /inbox channel remains fully supported in parallel.
- For WeChat Official Account articles (mp.weixin.qq.com):
  1. Direct raw_content fast path if provided.
  2. Fast realistic HTTP fetch via httpx.
  3. Headless Chromium fallback via Playwright if installed.
  4. If still blocked by captcha, marks `need_local` in manifest.json and alerts Worker KV.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

try:
    from markdownify import markdownify as html_to_md
except ImportError:
    html_to_md = None

from common import (
    RAW_DIR,
    WorkerClient,
    build_frontmatter,
    load_dotenv,
    load_manifest,
    now_ts,
    save_manifest,
    sha256_short,
    slugify_filename,
    sync_operational_alerts,
)

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

WECHAT_NOISE_PATTERNS = [
    r"^\s*点击上方[「“]?蓝字[」”]?\s*关注我们.*$",
    r"^\s*长按(下方)?二维码.*$",
    r"^\s*识别(下方)?二维码.*$",
    r"^\s*点赞[、,，\s]*在看.*$",
    r"^\s*觉得好看，请点这里.*$",
    r"^\s*预览时标签不可点.*$",
    r"^\s*微信扫一扫.*$",
    r"^\s*继续滑动看下一个.*$",
    r"^\s*向上滑动看下一个.*$",
]

CAPTCHA_MARKERS = [
    "环境异常",
    "wappoc_appmsgcaptcha",
    "去验证",
    "当前环境异常",
    "访问过于频繁",
]

TRACKING_PARAMS = {
    "chksm", "scene", "subscene", "clicktime", "enterid", "sessionid", "ascene",
    "fasttmpl_type", "fasttmpl_fullversion", "fasttmpl_flag", "realreporttime",
    "poc_token", "spm_id_from", "vd_source", "share_source", "share_medium",
    "share_plat", "share_session_id", "share_tag", "share_times", "bbid",
    "ts", "from", "isappinstalled",
}


def extract_and_normalize_url(raw_text: str) -> tuple[str, str, str, bool]:
    """Extract first http(s) URL from text, strip tracking params, and classify source_type."""
    m = re.search(r"https?://[^\s\"'<>]+", raw_text or "", re.IGNORECASE)
    if not m:
        return "", "", "unknown", False
    raw_url = re.sub(r"[),.;!?，。；！？]+$", "", m.group(0))
    parsed = urllib.parse.urlsplit(raw_url)
    qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    filtered = sorted(
        (k, v)
        for k, v in qs
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    )
    normalized = urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(filtered), "")
    )
    host = (parsed.hostname or "").lower()
    if host == "mp.weixin.qq.com":
        return normalized, host, "wechat", False
    if host == "bilibili.com" or host.endswith(".bilibili.com") or host == "b23.tv":
        return normalized, host, "bilibili", False
    return normalized, host, "unknown", True


def clean_markdown_noise(md_text: str) -> str:
    lines = md_text.splitlines()
    out: list[str] = []
    for line in lines:
        if any(re.match(pat, line) for pat in WECHAT_NOISE_PATTERNS):
            continue
        out.append(line.rstrip())
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_wechat_from_html(html: str, url: str) -> dict[str, Any] | None:
    if any(marker in html for marker in CAPTCHA_MARKERS) and 'id="js_content"' not in html:
        return None

    soup = BeautifulSoup(html, "html.parser")
    content_el = soup.find(id="js_content")
    if content_el is None:
        return None

    for tag in content_el.find_all(["script", "style", "iframe"]):
        tag.decompose()

    for img in content_el.find_all("img"):
        data_src = img.get("data-src")
        if data_src and not img.get("src"):
            img["src"] = data_src

    title_el = soup.find(id="activity-name")
    title = title_el.get_text(" ", strip=True) if title_el else ""
    if not title:
        m = re.search(r'var\s+msg_title\s*=\s*["\']([^"\']+)["\']', html)
        if m:
            title = m.group(1).strip()
    if not title:
        og_title = soup.find("meta", attrs={"property": "og:title"})
        if og_title and og_title.get("content"):
            title = str(og_title["content"]).strip()
    title = title or "未命名公众号文章"

    author_el = soup.find(id="js_name")
    author = author_el.get_text(" ", strip=True) if author_el else ""
    if not author:
        m = re.search(r'var\s+nickname\s*=\s*htmlDecode\(["\']([^"\']+)["\']\)', html)
        if m:
            author = m.group(1).strip()

    pub_ts = now_ts()
    ct_match = re.search(r'var\s+ct\s*=\s*["\'](\d{10})["\']', html)
    if ct_match:
        pub_ts = int(ct_match.group(1))

    if html_to_md is not None:
        md_body = html_to_md(str(content_el), heading_style="ATX", bullets="-")
    else:
        md_body = content_el.get_text("\n\n", strip=True)

    md_body = clean_markdown_noise(md_body)
    if len(md_body) < 40:
        return None

    return {
        "title": title,
        "author": author or "微信公众号",
        "published_at": pub_ts,
        "source_url": url,
        "body": md_body,
    }


def fetch_wechat_article(url: str, use_playwright: bool = True) -> tuple[dict[str, Any] | None, str]:
    try:
        with httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=25) as client:
            resp = client.get(url)
            if resp.status_code == 200:
                parsed = extract_wechat_from_html(resp.text, str(resp.url))
                if parsed:
                    return parsed, "httpx"
    except Exception as exc:
        print(f"  [httpx] error on {url}: {exc}")

    if not use_playwright:
        return None, "httpx_blocked"

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, "playwright_not_installed"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=BROWSER_HEADERS["User-Agent"],
                locale="zh-CN",
                viewport={"width": 1280, "height": 900},
            )
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)
            html = page.content()
            final_url = page.url
            browser.close()

        parsed = extract_wechat_from_html(html, final_url)
        if parsed:
            return parsed, "playwright"
        return None, "wechat_captcha_or_deleted"
    except Exception as exc:
        print(f"  [playwright] error on {url}: {exc}")
        return None, f"playwright_error:{exc}"


def save_wechat_raw_markdown(doc_id: str, article: dict[str, Any]) -> Path:
    out_dir = RAW_DIR / "wechat"
    out_dir.mkdir(parents=True, exist_ok=True)
    pub_dt = datetime.fromtimestamp(article["published_at"], tz=timezone.utc).strftime("%Y-%m-%d")
    slug = slugify_filename(article["title"])
    short_hash = doc_id.split("_")[-1][:10]
    filename = f"{pub_dt}_{slug}_{short_hash}.md"
    out_path = out_dir / filename

    fm = build_frontmatter(
        {
            "doc_id": doc_id,
            "source_type": "wechat",
            "privacy_level": "default",
            "title": article["title"],
            "author": article["author"],
            "source_url": article["source_url"],
            "published_at": article["published_at"],
            "collected_at": now_ts(),
        }
    )
    content = f"{fm}\n\n# {article['title']}\n\n{article['body']}\n"
    out_path.write_text(content, encoding="utf-8")
    return out_path


def process_single_wechat(
    url: str,
    manifest: dict[str, Any],
    raw_content: str | None = None,
    note: str | None = None,
    use_playwright: bool = True,
) -> tuple[str, str]:
    doc_id = f"wechat_{sha256_short(url, 16)}"
    existing = manifest["items"].get(doc_id)
    if existing and existing.get("status") in {"raw", "cleaned", "indexed"}:
        return "duplicate", doc_id

    if raw_content and len(raw_content.strip()) >= 40:
        title = (note or "手动粘贴公众号文章").strip()
        article = {
            "title": title,
            "author": "微信公众号",
            "published_at": now_ts(),
            "source_url": url,
            "body": clean_markdown_noise(raw_content),
        }
        method = "direct_raw_content"
    else:
        article, method = fetch_wechat_article(url, use_playwright=use_playwright)

    if article is None:
        manifest["items"][doc_id] = {
            "doc_id": doc_id,
            "source_type": "wechat",
            "url": url,
            "note": note or "",
            "status": "need_local",
            "error": method,
            "updated_at": now_ts(),
        }
        return "need_local", doc_id

    out_path = save_wechat_raw_markdown(doc_id, article)
    rel_path = out_path.relative_to(RAW_DIR.parent).as_posix()
    manifest["items"][doc_id] = {
        "doc_id": doc_id,
        "source_type": "wechat",
        "title": article["title"],
        "author": article["author"],
        "url": url,
        "published_at": article["published_at"],
        "raw_path": rel_path,
        "fetch_method": method,
        "status": "raw",
        "updated_at": now_ts(),
    }
    return "saved", doc_id


def dispatch_inbox_item(
    url: str,
    host: str,
    source_type: str,
    is_new_channel: bool,
    item_key: str,
    manifest: dict[str, Any],
    worker: WorkerClient,
    stats: dict[str, int],
    note: str | None = None,
    raw_content: str | None = None,
    use_playwright: bool = True,
) -> tuple[str, str]:
    """Process one normalized inbox URL and return (status, summary_message)."""
    if source_type == "wechat":
        status, doc_id = process_single_wechat(
            url,
            manifest,
            raw_content=raw_content,
            note=note,
            use_playwright=use_playwright,
        )
        stats[status] = stats.get(status, 0) + 1
        time.sleep(1.5)
        if status == "saved":
            rp = manifest["items"][doc_id].get("raw_path", "")
            return status, f"✅ 公众号文章已抢救至 `{rp}` (`{doc_id}`)"
        if status == "duplicate":
            return status, f"ℹ️ 重复链接，已存在记录 `{doc_id}`"
        return status, f"⚠️ 抓取受限，已标记为 `need_local` (`{doc_id}`)，可在主力电脑运行 `python scripts/local_fallback.py` 补录。"

    if source_type == "bilibili":
        bili_key = f"bili_inbox_{item_key}"
        if bili_key not in manifest["items"]:
            manifest["items"][bili_key] = {
                "doc_id": bili_key,
                "source_type": "bilibili",
                "url": url,
                "note": note or "",
                "status": "pending_bili_url",
                "updated_at": now_ts(),
            }
        stats["bilibili_queued"] = stats.get("bilibili_queued", 0) + 1
        return "bilibili_queued", f"📺 B 站视频已转交 `collect_bilibili.py` 处理：{url}"

    unk_key = f"unknown_{item_key}"
    manifest["items"][unk_key] = {
        "doc_id": unk_key,
        "source_type": "unknown",
        "host": host,
        "url": url,
        "note": note or "",
        "status": "unknown_channel",
        "updated_at": now_ts(),
    }
    stats["unknown"] = stats.get("unknown", 0) + 1
    if is_new_channel and worker.enabled:
        worker.set_alert(
            "new_channel_detected",
            f"收件箱检测到新渠道域名 ({host})，链接已暂存。请确认是否接入该渠道解析规则，以及是否需要开启隐私分级策略。",
            severity="info",
            meta={"host": host, "sample_url": url},
        )
    return "unknown", f"🆕 检测到新渠道域名 `{host}`，已暂存并向本地 Agent 发送新渠道提醒。"


def consume_github_issues_inbox(
    manifest: dict[str, Any],
    worker: WorkerClient,
    stats: dict[str, int],
    use_playwright: bool = True,
) -> None:
    if os.environ.get("ENABLE_GH_ISSUES_INBOX", "").strip().lower() != "true":
        print("[GH_INBOX] Opt-in fallback disabled (set ENABLE_GH_ISSUES_INBOX=true to enable).")
        return

    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not gh_token or not gh_repo or "/" not in gh_repo:
        print("[GH_INBOX] GITHUB_TOKEN or GITHUB_REPOSITORY not set, skipping GitHub Issues inbox.")
        return

    repo_owner = gh_repo.split("/", 1)[0].lower()
    gh_headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "second-brain-collector/1.0",
    }

    with httpx.Client(headers=gh_headers, timeout=25) as client:
        resp = client.get(
            f"https://api.github.com/repos/{gh_repo}/issues",
            params={"labels": "inbox", "state": "open", "per_page": 50, "sort": "created", "direction": "asc"},
        )
        if resp.status_code != 200:
            print(f"[GH_INBOX] Failed to list issues (HTTP {resp.status_code}): {resp.text[:200]}")
            return

        issues = [it for it in resp.json() if "pull_request" not in it]
        print(f"[GH_INBOX] Found {len(issues)} open 'inbox' issue(s) in {gh_repo}")

        for issue in issues:
            num = issue["number"]
            author_login = str((issue.get("user") or {}).get("login") or "").lower()
            if author_login != repo_owner:
                print(f"  - Issue #{num}: ignored (author '{author_login}' != owner '{repo_owner}')")
                continue
            title = str(issue.get("title") or "").strip()
            body = str(issue.get("body") or "").strip()
            combined = f"{body}\n{title}".strip()

            url, host, source_type, is_new_channel = extract_and_normalize_url(combined)
            if not url:
                comment_msg = "❌ 未在 Issue 正文或标题中找到合法的 `http(s)://` 链接，已跳过并关闭。"
                print(f"  - Issue #{num}: no valid URL found")
            else:
                print(f"  - Issue #{num} [{source_type}] {url}")
                note = title if title and title.lower() != "inbox" and url not in title else None
                _, comment_msg = dispatch_inbox_item(
                    url=url,
                    host=host,
                    source_type=source_type,
                    is_new_channel=is_new_channel,
                    item_key=f"gh{num}_{sha256_short(url, 10)}",
                    manifest=manifest,
                    worker=worker,
                    stats=stats,
                    note=note,
                    use_playwright=use_playwright,
                )
                print(f"    -> {comment_msg}")

            # Post result comment and close the issue so the inbox stays clean
            try:
                client.post(
                    f"https://api.github.com/repos/{gh_repo}/issues/{num}/comments",
                    json={"body": comment_msg},
                )
                client.patch(
                    f"https://api.github.com/repos/{gh_repo}/issues/{num}",
                    json={"state": "closed"},
                )
            except Exception as exc:
                print(f"  [GH_INBOX] Failed to comment/close issue #{num}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Consume GitHub Issues & Worker /inbox into 01_raw/")
    parser.add_argument("--no-playwright", action="store_true", help="Disable Playwright fallback")
    parser.add_argument("--url", help="Directly test fetching a single WeChat URL")
    args = parser.parse_args()

    load_dotenv()
    manifest = load_manifest()
    worker = WorkerClient()

    if args.url:
        status, doc_id = process_single_wechat(
            args.url,
            manifest,
            use_playwright=not args.no_playwright,
        )
        save_manifest(manifest)
        print(f"[DIRECT] {doc_id} -> {status}")
        return 0

    stats = {"saved": 0, "duplicate": 0, "need_local": 0, "bilibili_queued": 0, "unknown": 0}
    had_error = False

    try:
        # Channel 1: GitHub Issues with label "inbox" (proxy smart-routing friendly!)
        try:
            consume_github_issues_inbox(
                manifest=manifest,
                worker=worker,
                stats=stats,
                use_playwright=not args.no_playwright,
            )
        except Exception as exc:
            had_error = True
            print(f"[GH_INBOX ERROR] {exc}", file=sys.stderr)

        # Channel 2: Cloudflare Worker /inbox KV queue
        if worker.enabled:
            try:
                inbox_items = worker.list_inbox()
                print(f"[WORKER_INBOX] Fetched {len(inbox_items)} pending item(s) from Worker KV")
                for item in inbox_items:
                    item_id = item["id"]
                    url = item.get("normalized_url") or item.get("url", "")
                    host = item.get("host", "")
                    source_type = item.get("source_type", "unknown")
                    note = item.get("note")
                    raw_content = item.get("raw_content")

                    print(f"  - KV item [{source_type}] {url}")
                    status, msg = dispatch_inbox_item(
                        url=url,
                        host=host,
                        source_type=source_type,
                        is_new_channel=False,  # Worker /inbox already alerts on new channels
                        item_key=item_id,
                        manifest=manifest,
                        worker=worker,
                        stats=stats,
                        note=note,
                        raw_content=raw_content,
                        use_playwright=not args.no_playwright,
                    )
                    print(f"    -> {status}: {msg}")
                    worker.delete_inbox(item_id)
            except Exception as exc:
                had_error = True
                print(f"[WORKER_INBOX ERROR] {exc}", file=sys.stderr)
        else:
            print("[WORKER_INBOX] WORKER_BASE_URL or INGEST_TOKEN not configured, skipping Worker KV inbox.")
    finally:
        save_manifest(manifest)
        try:
            sync_operational_alerts(manifest, worker)
        except Exception as exc:
            print(f"[ALERTS WARN] {exc}", file=sys.stderr)

    print(f"[INBOX DONE] stats={stats} had_error={had_error}")
    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
