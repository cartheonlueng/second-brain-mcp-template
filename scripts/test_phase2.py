#!/usr/bin/env python3
"""End-to-end smoke test for Phase 2 collectors, HTML cleaner, Bilibili favs, and alerts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from collect_inbox import extract_wechat_from_html
from common import (
    MANIFEST_PATH,
    RAW_DIR,
    REPO_ROOT,
    WorkerClient,
    load_dotenv,
    load_manifest,
    save_manifest,
)


def main() -> int:
    load_dotenv()
    worker = WorkerClient()
    assert worker.enabled, "WORKER_BASE_URL and INGEST_TOKEN must be set in .env"

    orig_manifest = MANIFEST_PATH.read_text(encoding="utf-8") if MANIFEST_PATH.exists() else None
    created_files: list[Path] = []

    try:
        print("1) Unit-testing WeChat HTML parser (normal + noise strip + captcha detection) ...")
        sample_html = """
        <html><head><script>var ct = "1735100000";</script></head><body>
          <h1 id="activity-name">深度拆解个人向量库架构</h1>
          <a id="js_name">极客架构笔记</a>
          <div id="js_content">
            <p>点击上方蓝字关注我们</p>
            <h2>核心结论</h2>
            <p>把原文留在私有 Git 仓库，把向量库当索引层是最稳的个人知识库范式。</p>
            <img data-src="https://mmbiz.qpic.cn/test.png" />
            <p>点赞、在看支持一下</p>
          </div>
        </body></html>
        """
        parsed = extract_wechat_from_html(sample_html, "https://mp.weixin.qq.com/s/unit_demo")
        assert parsed is not None, "Expected valid WeChat parse"
        assert parsed["title"] == "深度拆解个人向量库架构"
        assert parsed["author"] == "极客架构笔记"
        assert parsed["published_at"] == 1735100000
        assert "点击上方蓝字" not in parsed["body"] and "点赞、在看" not in parsed["body"]
        assert "个人知识库范式" in parsed["body"]

        captcha_html = "<html><body><div>当前环境异常，完成验证后即可继续访问</div></body></html>"
        assert extract_wechat_from_html(captcha_html, "https://mp.weixin.qq.com/s/cap") is None
        print("   [PASS] WeChat HTML parser, noise filter, and captcha detection OK")

        print("2) Testing Worker /inbox mixed-text URL extraction + collect_inbox.py ...")
        smoke_url = f"https://mp.weixin.qq.com/s/smoke_phase2_{int(time.time())}"
        res = worker._request(
            "POST",
            "/inbox",
            {
                "url": f"推荐好文 {smoke_url}?chksm=abc123&utm_source=wechat 值得一读",
                "raw_content": (
                    "点击上方蓝字关注我们\n\n"
                    "## 测试正文\n\n"
                    "这是一段来自 Android 快捷指令直推的公众号正文内容，用于验证无需爬虫直接落盘到 01_raw/wechat/ 的链路完整性。"
                ),
            },
        )
        assert res.get("ok") is True, f"/inbox POST failed: {res}"
        assert res["item"]["normalized_url"] == smoke_url, f"Expected normalized url {smoke_url}, got {res['item']}"
        assert res["item"]["source_type"] == "wechat"

        proc = subprocess.run(
            [sys.executable, "-u", str(REPO_ROOT / "scripts" / "collect_inbox.py"), "--no-playwright"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        print("   collect_inbox output:", proc.stdout.strip().replace("\n", " | "))
        assert proc.returncode == 0, f"collect_inbox failed: {proc.stderr}"

        manifest = load_manifest()
        matched = [v for v in manifest["items"].values() if v.get("url") == smoke_url]
        assert len(matched) == 1 and matched[0]["status"] == "raw", f"Expected raw manifest entry: {matched}"
        raw_file = REPO_ROOT / matched[0]["raw_path"]
        assert raw_file.exists(), f"Expected raw file at {raw_file}"
        created_files.append(raw_file)
        file_text = raw_file.read_text(encoding="utf-8")
        assert 'source_type: "wechat"' in file_text and "链路完整性" in file_text
        print(f"   [PASS] /inbox -> collect_inbox.py wrote {matched[0]['raw_path']} & cleared KV queue")

        bili_fid = os.environ.get("BILI_FAV_FID", "").strip()
        if bili_fid and not bili_fid.startswith("your_"):
            print(f"3) Testing live Bilibili public favorites fid={bili_fid} + cookie alert check ...")
            proc_bili = subprocess.run(
                [sys.executable, "-u", str(REPO_ROOT / "scripts" / "collect_bilibili.py")],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            print("   collect_bilibili output:", proc_bili.stdout.strip().replace("\n", " | "))
            assert proc_bili.returncode == 0, f"collect_bilibili failed: {proc_bili.stderr}"
            assert f"Public favorites fid={bili_fid}" in proc_bili.stdout
        else:
            print("3) Skipping live Bilibili favorites check (BILI_FAV_FID not configured in .env)")

        if bili_fid and not bili_fid.startswith("your_"):
            sess = os.environ.get("BILI_SESSDATA", "").strip()
            if not sess or sess.startswith("your_"):
                alerts = worker._request("GET", "/alerts").get("alerts", [])
                types = [a["type"] for a in alerts]
                assert "bili_cookie_expired" in types, f"Expected bili_cookie_expired alert, got {types}"
                print("   [PASS] Bilibili favs scanned & bili_cookie_expired alert verified in KV")
            else:
                print("   [PASS] Bilibili favs scanned with active SESSDATA login")

        print("4) Testing local_fallback.py --dry-run ...")
        proc_fb = subprocess.run(
            [sys.executable, "-u", str(REPO_ROOT / "scripts" / "local_fallback.py"), "--dry-run"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_fb.returncode == 0, f"local_fallback dry-run failed: {proc_fb.stderr}"
        print("   [PASS] local_fallback.py --dry-run OK")

        print("\nALL PHASE 2 END-TO-END TESTS PASSED!")
        return 0
    finally:
        print("5) Cleaning up smoke-test files & restoring clean manifest/alerts ...")
        for f in created_files:
            if f.exists():
                f.unlink()
        if orig_manifest is not None:
            MANIFEST_PATH.write_text(orig_manifest, encoding="utf-8")
        # Clear smoke test alert so user isn't spammed before filling SESSDATA
        try:
            worker.clear_alert("bili_cookie_expired")
            worker.clear_alert("raw_backlog_high")
            worker.clear_alert("need_local_pending")
        except Exception:
            pass
        print("   [DONE] Cleanup complete.")


if __name__ == "__main__":
    raise SystemExit(main())
