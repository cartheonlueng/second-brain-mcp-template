#!/usr/bin/env python3
"""Render Daily-ZPD Markdown articles into crisp, mobile-first inline-CSS HTML emails.

Why not `gmail mutate send --md`?
- Built-in Markdown converters often mis-nest lists/blockquotes across headings and emit
  unstyled HTML with huge mobile indentation and cramped line-height.
- This script outputs clean, 100% inline-CSS editorial HTML optimized for phone screens
  and sends cleanly via `gmail mutate send --html --body-file` (or any SMTP/API client).
"""

from __future__ import annotations

import argparse
import html
import re
from datetime import datetime
from pathlib import Path


FONT_STACK = (
    '-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", '
    '"Microsoft YaHei", "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'
)
MONO_STACK = 'ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace'


def render_inline(text: str) -> str:
    """Convert inline Markdown (`code`, [label](url), **bold**, *italic*, bare URLs) to inline-styled HTML."""
    tokens: list[str] = []

    def stash(html_frag: str) -> str:
        idx = len(tokens)
        tokens.append(html_frag)
        return f"\x00TOK{idx}\x00"

    # 1. Inline code
    def repl_code(m: re.Match[str]) -> str:
        code_txt = html.escape(m.group(1))
        return stash(
            f'<code style="font-family:{MONO_STACK};font-size:13px;background:#f1f5f9;'
            f'color:#0f172a;padding:2px 6px;border-radius:4px;word-break:break-word;">{code_txt}</code>'
        )

    s = re.sub(r"`([^`\n]+)`", repl_code, text)

    # 2. Markdown links [text](url)
    def repl_md_link(m: re.Match[str]) -> str:
        label = html.escape(m.group(1))
        url = html.escape(m.group(2), quote=True)
        return stash(
            f'<a href="{url}" style="color:#2563eb;text-decoration:none;'
            f'border-bottom:1px solid #bfdbfe;word-break:break-word;">{label}</a>'
        )

    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", repl_md_link, s)

    # 3. Bare URLs
    def repl_bare_url(m: re.Match[str]) -> str:
        raw_url = m.group(1)
        trailing = ""
        while raw_url and raw_url[-1] in ".,;:)）】」》":
            trailing = raw_url[-1] + trailing
            raw_url = raw_url[:-1]
        esc_url = html.escape(raw_url, quote=True)
        display = html.escape(raw_url)
        return (
            stash(
                f'<a href="{esc_url}" style="color:#2563eb;text-decoration:none;'
                f'word-break:break-all;">{display}</a>'
            )
            + html.escape(trailing)
        )

    s = re.sub(r"(https?://[^\s<>\"']+)", repl_bare_url, s)

    # 4. Escape remaining raw HTML characters
    s = html.escape(s)

    # 5. Bold **...**
    s = re.sub(
        r"\*\*([^\n*](?:.*?[^\n*])?)\*\*",
        r'<strong style="color:#0f172a;font-weight:650;">\1</strong>',
        s,
    )

    # 6. Italic *...*
    s = re.sub(
        r"(?<!\*)\*([^\n*]+?)\*(?!\*)",
        r'<em style="font-style:italic;color:#334155;">\1</em>',
        s,
    )

    # 7. Restore stashed HTML tokens
    for idx, frag in enumerate(tokens):
        s = s.replace(f"\x00TOK{idx}\x00", frag)
    return s


def render_table(table_lines: list[str]) -> str:
    rows = []
    for ln in table_lines:
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        rows.append(cells)
    if len(rows) < 2:
        return ""
    header = rows[0]
    body_rows = [r for r in rows[2:] if any(c for c in r)]

    th_html = "".join(
        f'<th style="text-align:left;padding:10px 10px;background:#f1f5f9;color:#0f172a;'
        f'font-size:13.5px;font-weight:650;border:1px solid #cbd5e1;">{render_inline(c)}</th>'
        for c in header
    )
    tr_html = []
    for r_idx, row in enumerate(body_rows):
        bg = "#ffffff" if r_idx % 2 == 0 else "#f8fafc"
        tds = "".join(
            f'<td style="padding:9px 10px;background:{bg};color:#334155;font-size:13.5px;'
            f'line-height:1.6;border:1px solid #e2e8f0;vertical-align:top;">{render_inline(c)}</td>'
            for c in row
        )
        tr_html.append(f"<tr>{tds}</tr>")

    return (
        '<div style="overflow-x:auto;margin:16px 0;">'
        '<table style="width:100%;border-collapse:collapse;border-spacing:0;">'
        f"<thead><tr>{th_html}</tr></thead>"
        f"<tbody>{''.join(tr_html)}</tbody>"
        "</table></div>"
    )


def render_blocks(lines: list[str], *, section_mode: str = "body") -> str:
    """Render a list of Markdown lines into clean HTML blocks with strict section isolation."""
    out: list[str] = []
    i = 0
    n = len(lines)

    base_font = "13.5px" if section_mode in ("intro", "refs") else "15.5px"
    base_color = "#475569" if section_mode in ("intro", "refs") else "#1e293b"
    base_lh = "1.7" if section_mode in ("intro", "refs") else "1.82"

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Horizontal rule
        if re.fullmatch(r"[-*_]{3,}", stripped):
            out.append('<hr style="border:none;border-top:1px solid #e2e8f0;margin:22px 0;" />')
            i += 1
            continue

        # Fenced code block
        if stripped.startswith("```"):
            code_lines = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            code_html = html.escape("\n".join(code_lines))
            out.append(
                f'<pre style="margin:14px 0;padding:12px 14px;background:#0f172a;color:#e2e8f0;'
                f'border-radius:8px;overflow-x:auto;font-family:{MONO_STACK};font-size:13px;'
                f'line-height:1.6;"><code>{code_html}</code></pre>'
            )
            continue

        # Headings (## or ###)
        hm = re.match(r"^(#{2,4})\s+(.+)$", stripped)
        if hm:
            level = len(hm.group(1))
            heading_txt = hm.group(2).strip()
            if level == 2:
                out.append(
                    f'<h2 style="margin:26px 0 12px 0;padding-left:11px;border-left:4px solid #2563eb;'
                    f'font-size:18px;line-height:1.4;font-weight:700;color:#0f172a;">'
                    f'{render_inline(heading_txt)}</h2>'
                )
            else:
                out.append(
                    f'<h3 style="margin:24px 0 10px 0;padding-left:10px;border-left:3.5px solid #2563eb;'
                    f'font-size:17px;line-height:1.45;font-weight:700;color:#0f172a;">'
                    f'{render_inline(heading_txt)}</h3>'
                )
            i += 1
            continue

        # Blockquote (> ...)
        if stripped.startswith(">"):
            q_lines = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            q_text = "\n".join(q_lines).strip()
            is_reflect = ("反问" in q_text) or ("核心金句" in q_text) or ("纠偏" in q_text) or (len(q_lines) == 1 and len(q_text) < 180 and ("“" in q_text or '"' in q_text))
            if is_reflect:
                bg, border, txt_c = "#fffbeb", "#f59e0b", "#78350f"
            elif "已将今日主题" in q_text or "second-brain" in q_text:
                bg, border, txt_c = "#f0fdf4", "#22c55e", "#166534"
            else:
                bg, border, txt_c = "#f8fafc", "#3b82f6", "#334155"
            q_html = "<br />".join(render_inline(ql) for ql in q_lines if ql.strip())
            out.append(
                f'<div style="margin:16px 0;padding:13px 15px;background:{bg};'
                f'border-left:4px solid {border};border-radius:0 8px 8px 0;'
                f'font-size:{14.5 if is_reflect else 14}px;line-height:1.75;color:{txt_c};">'
                f"{q_html}</div>"
            )
            continue

        # Markdown pipe table
        if "|" in stripped and i + 1 < n and re.match(r"^\s*\|?[\s:-]+\|[\s|:-]*$", lines[i + 1]):
            t_lines = []
            while i < n and "|" in lines[i] and lines[i].strip():
                t_lines.append(lines[i])
                i += 1
            out.append(render_table(t_lines))
            continue

        # Quiz numbered items (1. 2. 3.) get distinct Q1/Q2/Q3 cards
        if section_mode == "quiz" and re.match(r"^\d+\.\s+", stripped):
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                qm = re.match(r"^(\d+)\.\s+(.+)$", lines[i].strip())
                assert qm
                q_num = qm.group(1)
                q_parts = [qm.group(2)]
                i += 1
                while i < n and lines[i].strip() and not re.match(r"^(\d+\.\s+|#{1,4}\s+|>\s?|[-*_]{3,})", lines[i].strip()):
                    q_parts.append(lines[i].strip())
                    i += 1
                q_body = " ".join(q_parts)
                out.append(
                    '<div style="margin:12px 0;padding:13px 14px;background:#ffffff;'
                    'border:1px solid #c7d2fe;border-radius:8px;">'
                    f'<div style="margin-bottom:6px;"><span style="display:inline-block;'
                    f'background:#4f46e5;color:#ffffff;font-size:12px;font-weight:700;'
                    f'padding:2px 8px;border-radius:999px;letter-spacing:0.3px;">Q{q_num}</span></div>'
                    f'<div style="font-size:15px;line-height:1.75;color:#1e293b;">{render_inline(q_body)}</div>'
                    "</div>"
                )
                while i < n and not lines[i].strip():
                    i += 1
            continue

        # Ordered list (1. 2. 3.) with optional nested bullet sub-items
        if re.match(r"^\d+\.\s+", stripped):
            items_html: list[str] = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                om = re.match(r"^(\d+)\.\s+(.+)$", lines[i].strip())
                assert om
                num = om.group(1)
                item_lines = [om.group(2)]
                sub_bullets: list[str] = []
                i += 1
                while i < n:
                    nxt = lines[i]
                    ns = nxt.strip()
                    if not ns:
                        j = i + 1
                        while j < n and not lines[j].strip():
                            j += 1
                        if j < n and re.match(r"^  +[-*]\s+", lines[j]):
                            i += 1
                            continue
                        break
                    if re.match(r"^(#{1,4}\s+|>\s?|[-*_]{3,}|\d+\.\s+)", ns):
                        break
                    if re.match(r"^\s{2,}[-*]\s+", nxt):
                        sub_bullets.append(re.sub(r"^\s*[-*]\s+", "", nxt))
                    elif re.match(r"^[-*]\s+", ns):
                        break
                    else:
                        item_lines.append(ns)
                    i += 1

                if section_mode == "refs":
                    body_html = "<br />".join(render_inline(x) for x in item_lines)
                    items_html.append(
                        f'<div style="margin:0 0 10px 0;padding-left:22px;text-indent:-22px;'
                        f'font-size:13px;line-height:1.65;color:#475569;">'
                        f'<strong style="color:#334155;">[{num}]</strong> {body_html}</div>'
                    )
                else:
                    body_html = "<br />".join(render_inline(x) for x in item_lines)
                    sub_html = ""
                    if sub_bullets:
                        sub_lis = "".join(
                            f'<li style="margin:6px 0;color:#334155;font-size:14.5px;line-height:1.75;">'
                            f'{render_inline(sb)}</li>'
                            for sb in sub_bullets
                        )
                        sub_html = f'<ul style="margin:8px 0 4px 0;padding-left:18px;">{sub_lis}</ul>'
                    items_html.append(
                        f'<li style="margin:0 0 12px 0;font-size:{base_font};line-height:{base_lh};'
                        f'color:{base_color};">{body_html}{sub_html}</li>'
                    )
                while i < n and not lines[i].strip():
                    i += 1

            if section_mode == "refs":
                out.append("".join(items_html))
            else:
                out.append(
                    f'<ol style="margin:12px 0 16px 0;padding-left:20px;">{"".join(items_html)}</ol>'
                )
            continue

        # Unordered bullet list (- or *)
        if re.match(r"^[-*]\s+", stripped):
            lis: list[str] = []
            while i < n and re.match(r"^[-*]\s+", lines[i].strip()):
                b_txt = re.sub(r"^[-*]\s+", "", lines[i].strip())
                i += 1
                while i < n and lines[i].strip() and not re.match(
                    r"^([-*]\s+|\d+\.\s+|#{1,4}\s+|>\s?|[-*_]{3,})", lines[i].strip()
                ):
                    b_txt += " " + lines[i].strip()
                    i += 1
                lis.append(
                    f'<li style="margin:0 0 10px 0;font-size:{base_font};line-height:{base_lh};'
                    f'color:{base_color};">{render_inline(b_txt)}</li>'
                )
            out.append(f'<ul style="margin:10px 0 14px 0;padding-left:18px;">{"".join(lis)}</ul>')
            continue

        # Regular paragraph
        p_lines = [stripped]
        i += 1
        while i < n:
            ns = lines[i].strip()
            if not ns or re.match(r"^(#{1,4}\s+|>\s?|[-*]\s+|\d+\.\s+|[-*_]{3,}|```)", ns):
                break
            p_lines.append(ns)
            i += 1
        p_html = "<br />".join(render_inline(pl) for pl in p_lines)
        out.append(
            f'<p style="margin:0 0 14px 0;font-size:{base_font};line-height:{base_lh};'
            f'color:{base_color};">{p_html}</p>'
        )

    return "\n".join(out)


def render_zpd_article_html(
    md_text: str,
    *,
    date_str: str | None = None,
    domain_label: str = "DAILY ZPD · 每日认知盲区拓展",
    include_reply_footer: bool = True,
) -> tuple[str, str]:
    """Return (extracted_title, full_inline_html) for a Daily-ZPD Markdown document."""
    today = date_str or datetime.now().strftime("%Y-%m-%d")
    lines = md_text.replace("\r\n", "\n").splitlines()

    h1_idx = None
    title = f"每日认知盲区拓展 ({today})"
    for idx, ln in enumerate(lines):
        m = re.match(r"^#\s+(.+)$", ln.strip())
        if m:
            h1_idx = idx
            title = m.group(1).strip()
            break

    if h1_idx is not None:
        intro_lines = lines[:h1_idx]
        while intro_lines and (not intro_lines[-1].strip() or re.fullmatch(r"[-*_]{3,}", intro_lines[-1].strip())):
            intro_lines.pop()
        rest_lines = lines[h1_idx + 1 :]
    else:
        intro_lines = []
        rest_lines = lines

    ref_idx = None
    quiz_idx = None
    for idx, ln in enumerate(rest_lines):
        s = ln.strip()
        if ref_idx is None and re.match(r"^#{2,3}\s+.*参考来源", s):
            ref_idx = idx
        if quiz_idx is None and re.match(r"^#{2,3}\s+.*(核心原理检验|闭环检验|检验题)", s):
            quiz_idx = idx

    cut_points = sorted(p for p in [ref_idx, quiz_idx] if p is not None)
    body_end = cut_points[0] if cut_points else len(rest_lines)
    main_body_lines = rest_lines[:body_end]
    while main_body_lines and (not main_body_lines[-1].strip() or re.fullmatch(r"[-*_]{3,}", main_body_lines[-1].strip())):
        main_body_lines.pop()

    ref_lines: list[str] = []
    if ref_idx is not None:
        ref_end = quiz_idx if (quiz_idx is not None and quiz_idx > ref_idx) else len(rest_lines)
        ref_lines = rest_lines[ref_idx + 1 : ref_end]
        while ref_lines and (not ref_lines[-1].strip() or re.fullmatch(r"[-*_]{3,}", ref_lines[-1].strip())):
            ref_lines.pop()

    quiz_lines: list[str] = []
    trailing_sync_lines: list[str] = []
    if quiz_idx is not None:
        raw_quiz = rest_lines[quiz_idx + 1 :]
        for ql in raw_quiz:
            if ql.strip().startswith(">") and ("已将今日主题" in ql or "second-brain" in ql):
                trailing_sync_lines.append(ql)
            else:
                quiz_lines.append(ql)

    parts: list[str] = []

    parts.append(
        '<div style="padding:20px 18px 18px 18px;background:#0f172a;border-radius:12px 12px 0 0;">'
        f'<div style="font-size:11.5px;font-weight:700;letter-spacing:1.2px;color:#60a5fa;'
        f'text-transform:uppercase;margin-bottom:8px;">{html.escape(domain_label)} &nbsp;·&nbsp; {html.escape(today)}</div>'
        f'<h1 style="margin:0;font-size:21px;line-height:1.4;font-weight:700;color:#ffffff;">'
        f'{html.escape(title)}</h1>'
        "</div>"
    )

    inner: list[str] = []

    if intro_lines:
        intro_html = render_blocks(intro_lines, section_mode="intro")
        inner.append(
            '<div style="margin:0 0 22px 0;padding:14px 15px;background:#f8fafc;'
            'border:1px solid #e2e8f0;border-radius:10px;">'
            '<div style="font-size:12px;font-weight:700;color:#64748b;letter-spacing:0.5px;'
            'margin-bottom:8px;">🧭 今日难度校准与知识库联动</div>'
            f"{intro_html}</div>"
        )

    inner.append(render_blocks(main_body_lines, section_mode="body"))

    if ref_lines:
        ref_html = render_blocks(ref_lines, section_mode="refs")
        inner.append(
            '<div style="margin:26px 0 20px 0;padding:14px 15px;background:#f8fafc;'
            'border:1px solid #e2e8f0;border-radius:10px;">'
            '<div style="font-size:14px;font-weight:700;color:#334155;margin-bottom:10px;">'
            '📚 参考来源（可核实原始文献）</div>'
            f"{ref_html}</div>"
        )

    if quiz_lines:
        quiz_html = render_blocks(quiz_lines, section_mode="quiz")
        inner.append(
            '<div style="margin:22px 0 18px 0;padding:16px 15px;background:#eef2ff;'
            'border:1px solid #c7d2fe;border-radius:12px;">'
            '<div style="font-size:16px;font-weight:700;color:#312e81;margin-bottom:4px;">'
            '✍️ 核心原理检验（3 道非开放性具体问题）</div>'
            '<div style="font-size:13px;color:#4338ca;margin-bottom:12px;">'
            '直接点「回复」按 Q1 / Q2 / Q3 写下你的思考，系统会自动批改并更新掌握度记录。</div>'
            f"{quiz_html}</div>"
        )

    if trailing_sync_lines:
        inner.append(render_blocks(trailing_sync_lines, section_mode="body"))

    if include_reply_footer:
        inner.append(
            '<div style="margin-top:20px;padding-top:14px;border-top:1px solid #e2e8f0;'
            'font-size:12px;line-height:1.65;color:#94a3b8;">'
            '直接点击邮件中的 <strong style="color:#64748b;">「回复」</strong> 写下答案即可（无需删除下方引用原文）。<br />'
            f'<span style="font-family:{MONO_STACK};font-size:11px;color:#cbd5e1;">'
            f'[Daily-ZPD-BOT | role:article | date:{html.escape(today)}]</span>'
            "</div>"
        )

    parts.append(
        '<div style="padding:20px 16px 18px 16px;background:#ffffff;'
        'border:1px solid #e2e8f0;border-top:none;border-radius:0 0 12px 12px;">'
        f"{''.join(inner)}</div>"
    )

    full_html = (
        f'<div style="margin:0;padding:8px 6px;background:#f1f5f9;font-family:{FONT_STACK};'
        f'-webkit-font-smoothing:antialiased;">'
        f'<div style="max-width:680px;margin:0 auto;">{"".join(parts)}</div>'
        "</div>"
    )
    return title, full_html


def main() -> int:
    parser = argparse.ArgumentParser(description="Render Daily-ZPD Markdown to mobile-friendly HTML email")
    parser.add_argument("--input", required=True, help="Input Markdown file path")
    parser.add_argument("--output", required=True, help="Output HTML file path")
    parser.add_argument("--date", default="", help="Override date string (YYYY-MM-DD)")
    args = parser.parse_args()

    md_text = Path(args.input).read_text(encoding="utf-8")
    title, html_out = render_zpd_article_html(md_text, date_str=args.date or None)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_out, encoding="utf-8")
    print(f"RENDERED_OK | title={title} | bytes={len(html_out.encode('utf-8'))} | output={out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
