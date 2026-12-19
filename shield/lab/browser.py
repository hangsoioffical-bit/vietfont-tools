"""Headless Chromium access for the fidelity gate, L0 DOM attacks and screenshot channels.

Playwright's bundled browser revision may not match the installed one; we fall back to any installed
chrome-headless-shell / chromium under ms-playwright, or $SHIELD_CHROMIUM. The version is reported by
`browser_version()` and logged by every benchmark.
"""
from __future__ import annotations

import glob
import os

import cv2
import numpy as np

_CANDIDATES = (
    os.path.expandvars(r'%LOCALAPPDATA%/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell.exe'),
    os.path.expandvars(r'%LOCALAPPDATA%/ms-playwright/chromium-*/*/chrome.exe'),
    os.path.expanduser('~/.cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell'),
    os.path.expanduser('~/.cache/ms-playwright/chromium-*/*/chrome'),
)


# Chromium flags that lower memory without changing what is rasterised (headless Chromium rasterises in software;
# /dev/shm is 64 MB in containers, which crashes large captures). Extra flags: $SHIELD_CHROMIUM_ARGS.
LEAN_ARGS = ('--disable-gpu', '--disable-dev-shm-usage', '--disable-extensions', '--disable-background-networking',
             '--disable-component-update', '--disable-sync', '--no-first-run', '--mute-audio')
TILE_PX = 4096      # a full-page capture taller than this is taken in tiles of this height and stitched

_FULL_SIZE_JS = """() => { const b = document.body, e = document.documentElement;
  return [Math.max(b ? b.scrollWidth : 0, e.scrollWidth, b ? b.offsetWidth : 0, e.offsetWidth, b ? b.clientWidth : 0, e.clientWidth),
          Math.max(b ? b.scrollHeight : 0, e.scrollHeight, b ? b.offsetHeight : 0, e.offsetHeight, b ? b.clientHeight : 0, e.clientHeight)]; }"""


def _launch_args():
    extra = os.environ.get('SHIELD_CHROMIUM_ARGS', '').split()
    return list(LEAN_ARGS) + extra


def capture_full_page(pg, tile=None) -> np.ndarray:
    """Full-page screenshot as uint8 BGR, the pixels of pg.screenshot(full_page=True).

    A tall page is captured in clips of `tile` CSS px (device scale 1) written into one 8-bit array: Chromium then
    rasterises one tile at a time instead of one bitmap of the whole page (about 1 GB for a 100k-character page
    at phone width), and no PNG of the whole page is held."""
    tile = tile or TILE_PX
    w, h = pg.evaluate(_FULL_SIZE_JS)
    if h <= tile:
        png = pg.screenshot(full_page=True)
        return cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    out = None
    for y in range(0, h, tile):
        png = pg.screenshot(full_page=True, clip={'x': 0, 'y': y, 'width': w, 'height': min(tile, h - y)})
        part = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        del png
        if out is None:
            k = part.shape[1] / w                      # device pixels per CSS px
            out = np.empty((int(round(h * k)), part.shape[1], 3), np.uint8)
        y0 = int(round(y * out.shape[1] / w))
        out[y0:y0 + part.shape[0]] = part[:out.shape[0] - y0]
    return out


def executable():
    env = os.environ.get('SHIELD_CHROMIUM')
    if env and os.path.exists(env):
        return env
    for pat in _CANDIDATES:
        hits = sorted(glob.glob(pat))
        if hits:
            return hits[-1]
    return None


class Browser:
    """Context manager holding one Chromium instance."""

    def __init__(self):
        self._pw = None
        self.browser = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        try:
            self.browser = self._pw.chromium.launch(args=_launch_args())
        except Exception:
            exe = executable()
            if not exe:
                self._pw.stop()
                raise
            self.browser = self._pw.chromium.launch(executable_path=exe, args=_launch_args())
        return self

    def __exit__(self, *exc):
        try:
            self.browser.close()
        finally:
            self._pw.stop()

    @property
    def version(self):
        return self.browser.version

    def page(self, width=900, height=600, scale=1.0):
        return self.browser.new_page(viewport={'width': width, 'height': height}, device_scale_factor=scale)

    def screenshot(self, html: str, *, width=900, scale=1.0, full_page=True, wait_ms=150, as_uint8=False):
        pg = self.page(width=width, scale=scale)
        try:
            pg.set_content(html, wait_until='load')
            pg.evaluate('document.fonts.ready.then(() => true)')
            if wait_ms:
                pg.wait_for_timeout(wait_ms)
            if full_page:
                img = capture_full_page(pg)
            else:
                img = cv2.imdecode(np.frombuffer(pg.screenshot(), np.uint8), cv2.IMREAD_COLOR)
            boxes = pg.evaluate("""() => Array.from(document.querySelectorAll('.doc > *')).map(e => {
                const r = e.getBoundingClientRect(); return [Math.round(r.x*100)/100, Math.round(r.y*100)/100,
                Math.round(r.width*100)/100, Math.round(r.height*100)/100]; })""")
            texts = pg.evaluate("() => document.body.innerText")
        finally:
            pg.close()
        return (img if as_uint8 else img.astype(np.float32)), boxes, texts   # uint8 = 1/4 of the memory


    def render(self, html: str, *, width=900, scale=1.0, js=None, wait_ms=150, retries=2):
        """Full-page screenshot (float32 BGR) and the result of an optional JS function evaluated first.

        Chromium occasionally fails a capture under heavy load ('Unable to capture screenshot'); the page is
        then rebuilt and captured again (at most `retries` times). Results are unaffected."""
        for attempt in range(retries + 1):
            try:
                return self._render(html, width=width, scale=scale, js=js, wait_ms=wait_ms)
            except Exception as exc:
                if 'Unable to capture screenshot' not in str(exc) or attempt == retries:
                    raise

    def _render(self, html: str, *, width=900, scale=1.0, js=None, wait_ms=150):
        pg = self.page(width=width, scale=scale)
        try:
            pg.set_content(html, wait_until='load')
            pg.evaluate('document.fonts.ready.then(() => true)')
            if wait_ms:
                pg.wait_for_timeout(wait_ms)
            res = pg.evaluate(js) if js else None
            img = capture_full_page(pg)
        finally:
            pg.close()
        return img.astype(np.float32), res


def screenshot_pages(htmls, *, width=900, browser: Browser | None = None, scale=1.0, as_uint8=False):
    """Screenshots (float32 BGR, or uint8 with as_uint8) and paragraph boxes for each html."""
    own = browser is None
    b = Browser().__enter__() if own else browser
    try:
        shots, boxes = [], []
        for h in htmls:
            img, bx, _t = b.screenshot(h, width=width, scale=scale, as_uint8=as_uint8)
            shots.append(img)
            boxes.append(bx)
        return shots, boxes
    finally:
        if own:
            b.__exit__(None, None, None)


def browser_version():
    try:
        with Browser() as b:
            return b.version
    except Exception as exc:
        return 'unavailable: %s' % exc
