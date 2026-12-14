"""Screenshot pages of a running dashboard. Run by scripts/compare through scripts/playwright.

usage: shoot.py <out-dir> <page>...   (the dashboard is at http://bosgame:8600, mapped to 127.0.0.1:$COMPARE_PORT, default 8600)
A page the server answers 404 for is skipped, so a page new on the after side is simply missing from before/.
"""
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PATHS = {"now": "/", "activity": "/activity", "metrics": "/metrics", "report": "/report", "config": "/config"}
VIEWS = {"desktop": {"width": 1280, "height": 800}, "phone": {"width": 390, "height": 844}}
out = Path(sys.argv[1])
pages = sys.argv[2:]
out.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    exe = os.environ.get("CHROMIUM") or None
    browser = p.chromium.launch(executable_path=exe, args=[f"--host-resolver-rules=MAP bosgame:8600 127.0.0.1:{os.environ.get('COMPARE_PORT', '8600')}", "--no-sandbox"])
    for scheme in ("light", "dark"):
        for view, size in VIEWS.items():
            ctx = browser.new_context(viewport=size, color_scheme=scheme)  # type: ignore[arg-type]
            page = ctx.new_page()
            for name in pages:
                response = page.goto("http://bosgame:8600" + PATHS.get(name, "/" + name), wait_until="networkidle")
                if response is None or response.status == 404:
                    print(f"skip {name}: not on this side")
                    continue
                page.screenshot(path=str(out / f"{name}-{view}-{scheme}.png"), full_page=True)
            ctx.close()
    browser.close()
