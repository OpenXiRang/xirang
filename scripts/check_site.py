"""Headless Chromium verification of the built static site under site/dist.

Starts ``vite preview`` on 4173 and asserts theme/lang toggles, no horizontal
overflow at two viewports, default scrollbar-width on scrollables, and zero
console errors across all five views. Screenshots go to site/_shots/ and are
removed unless ``--keep``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DIST = SITE / "dist"
PORT = 4173
BASE = f"http://127.0.0.1:{PORT}/xirang/"
VIEWS = 5
BOOT = "XIRANG_CHECK_SITE_BOOT"


def ensure_playwright() -> None:
    try:
        import playwright  # noqa: F401
    except ImportError:
        if os.environ.get(BOOT):
            raise SystemExit("playwright missing after re-exec")
        env = os.environ.copy()
        env[BOOT] = "1"
        os.execvpe(
            "uv",
            ["uv", "run", "--with", "playwright", sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
            env,
        )


def node_bin() -> str:
    found = shutil.which("node")
    if found:
        return found
    win = os.environ.get("MIMO_NODE")
    if win and Path(win).is_file():
        return win
    raise SystemExit("node not found")


def port_open(port: int) -> bool:
    s = socket.socket()
    s.settimeout(0.4)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def start_preview() -> tuple[subprocess.Popen | None, bool]:
    """Return (process, owned). Reuse an already-serving preview on 4173."""
    if port_open(PORT):
        import urllib.request

        try:
            with urllib.request.urlopen(BASE, timeout=3) as r:
                if r.status == 200:
                    return None, False
        except OSError:
            pass
        raise SystemExit(f"port {PORT} already in use")
    log = open(SITE / "_preview.log", "w", encoding="utf-8")
    proc = subprocess.Popen(
        [node_bin(), "node_modules/vite/bin/vite.js", "preview", "--port", str(PORT), "--strictPort"],
        cwd=SITE,
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if port_open(PORT):
            return proc, True
        if proc.poll() is not None:
            log.flush()
            raise SystemExit(f"preview exited rc={proc.returncode}")
        time.sleep(0.2)
    proc.kill()
    raise SystemExit("preview did not open port 4173")


def silence_ext(page) -> None:
    page.route("https://fonts.googleapis.com/**", lambda r: r.fulfill(status=200, content_type="text/css", body=""))
    page.route("https://fonts.gstatic.com/**", lambda r: r.fulfill(status=200, body=b""))


def attach_errors(page) -> list[str]:
    errors: list[str] = []
    page.on("console", lambda m: errors.append(f"console:{m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror:{e}"))
    return errors


def check_theme_lang(page) -> None:
    themes = set()
    langs = set()
    for i in range(4):
        themes.add(page.evaluate("document.documentElement.dataset.theme || ''"))
        langs.add(page.evaluate("document.documentElement.lang || ''"))
        page.click(".seal-btn[aria-label=theme]")
        if i == 1:
            page.click(".seal-btn[aria-label=language]")
    assert themes <= {"light", "dark"} and len(themes) == 2, f"theme states {themes}"
    assert "scheduled" not in themes, "scheduled theme must not exist"
    assert any(l.startswith("en") for l in langs) and any(l.startswith("zh") for l in langs), f"langs {langs}"


def check_overflow(page, w: int, h: int) -> None:
    page.set_viewport_size({"width": w, "height": h})
    page.wait_for_timeout(80)
    sw = page.evaluate("document.documentElement.scrollWidth")
    iw = page.evaluate("window.innerWidth")
    assert sw <= iw, f"{w}x{h}: scrollWidth {sw} > innerWidth {iw}"


def check_scrollbars(page) -> None:
    bad = page.evaluate(
        """() => {
      const out = [];
      for (const el of document.querySelectorAll('*')) {
        const s = getComputedStyle(el);
        const scr = (v) => v === 'auto' || v === 'scroll';
        if (!(scr(s.overflowX) || scr(s.overflowY))) continue;
        if (s.scrollbarWidth !== 'auto') {
          out.push({tag: el.tagName, cls: String(el.className), sw: s.scrollbarWidth});
        }
      }
      return out;
    }"""
    )
    assert not bad, f"scrollbarWidth != auto: {bad}"


def check_views(page) -> list[str]:
    errors: list[str] = []
    tags = page.locator("nav.ridge-nav .tag")
    n = tags.count()
    assert n == VIEWS, f"expected {VIEWS} nav tags, got {n}"
    for i in range(n):
        errors.clear()
        tags.nth(i).click()
        page.wait_for_timeout(120)
        check_scrollbars(page)
        assert not errors, f"view {i} errors: {errors}"
    return errors


def shots(page, keep: bool) -> None:
    out = SITE / "_shots"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(reduced_motion="no-preference")
    page.evaluate("document.documentElement.dataset.theme='light'")
    page.wait_for_timeout(60)
    page.screenshot(path=str(out / "light-1440.png"), full_page=False)
    page.evaluate("document.documentElement.dataset.theme='dark'")
    page.wait_for_timeout(60)
    page.screenshot(path=str(out / "dark-1440.png"), full_page=False)
    page.set_viewport_size({"width": 390, "height": 844})
    page.evaluate("document.documentElement.dataset.theme='light'")
    page.wait_for_timeout(60)
    page.screenshot(path=str(out / "light-390.png"), full_page=False)
    page.evaluate("document.documentElement.dataset.theme='dark'")
    page.wait_for_timeout(60)
    page.screenshot(path=str(out / "dark-390.png"), full_page=False)
    page.emulate_media(reduced_motion="reduce")
    page.evaluate("document.documentElement.dataset.theme='light'")
    page.set_viewport_size({"width": 1440, "height": 900})
    page.wait_for_timeout(60)
    page.screenshot(path=str(out / "reduced-motion.png"), full_page=False)
    if not keep:
        shutil.rmtree(out, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep site/_shots")
    args = ap.parse_args()
    ensure_playwright()
    from playwright.sync_api import sync_playwright

    if not (DIST / "index.html").is_file():
        raise SystemExit("site/dist/index.html missing — run npm --prefix site run build")
    proc, owned = start_preview()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            silence_ext(page)
            errors = attach_errors(page)
            page.goto(BASE, wait_until="networkidle")
            assert page.locator("#root").count() == 1, "root missing"
            assert not errors, f"load errors: {errors}"
            check_theme_lang(page)
            assert not errors, f"theme/lang errors: {errors}"
            check_overflow(page, 1440, 900)
            check_overflow(page, 390, 844)
            page.set_viewport_size({"width": 1440, "height": 900})
            check_scrollbars(page)
            check_views(page)
            shots(page, args.keep)
            browser.close()
    finally:
        if owned and proc is not None:
            proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
    print("check_site ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
