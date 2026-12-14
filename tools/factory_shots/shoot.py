"""Chromium discovery, the Playwright shooter and the side-by-side sheets."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

VIEWS = {"desktop": {"width": 1280, "height": 800}, "phone": {"width": 390, "height": 844}}


def find_chromium() -> str:
    """The system Chromium (CHROMIUM overrides), else Playwright's own, installed on demand ("" means that)."""
    env = os.environ.get("CHROMIUM")
    if env:
        return env
    for name in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(name)
        if found:
            return found
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True, stdout=sys.stderr)
    return ""


def shoot_pages(base_url: str, host_map: str | None, pages: dict[str, str], out: Path, chromium: str) -> None:
    """Shoot each page light and dark, desktop and phone, into out/<page>-<view>-<scheme>.png.

    host_map "bosgame:8600=127.0.0.1:8601" makes Chromium resolve that host to our server.
    A page answering 404 is skipped: it is new on the other side.
    """
    from playwright.sync_api import sync_playwright

    out.mkdir(parents=True, exist_ok=True)
    args = ["--no-sandbox"]
    if host_map:
        host, target = host_map.split("=")
        args.append(f"--host-resolver-rules=MAP {host.split(':')[0]} {target.split(':')[0]}")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium or None, args=args)
        for scheme in ("light", "dark"):
            for view, size in VIEWS.items():
                ctx = browser.new_context(viewport=size, color_scheme=scheme)  # type: ignore[arg-type]
                page = ctx.new_page()
                for name, path in pages.items():
                    response = page.goto(base_url + path, wait_until="networkidle")
                    if response is None or response.status == 404:
                        print(f"skip {name}: not on this side")
                        continue
                    page.screenshot(path=str(out / f"{name}-{view}-{scheme}.png"), full_page=True)
                ctx.close()
        browser.close()


def make_sheets(out: Path, gap: int = 24, max_width: int = 1600) -> None:
    """out/cmp/<shot>.png: before on the left, after on the right, scaled to max_width, 256 colours."""
    (out / "cmp").mkdir(exist_ok=True)
    for after in sorted((out / "after").glob("*.png")):
        before = out / "before" / after.name
        if not before.is_file():
            continue
        with Image.open(before) as bf, Image.open(after) as af:
            b, a = bf.convert("RGB"), af.convert("RGB")
            sheet = Image.new("RGB", (b.width + gap + a.width, max(b.height, a.height)), "white")
            sheet.paste(b, (0, 0))
            sheet.paste(a, (b.width + gap, 0))
        if sheet.width > max_width:
            sheet = sheet.resize((max_width, max(1, round(sheet.height * max_width / sheet.width))), Image.Resampling.LANCZOS)
        sheet.quantize(256).save(out / "cmp" / after.name, optimize=True)
