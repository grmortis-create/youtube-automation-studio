"""Headless-browser page capture for "show the real source" visuals.

Captures a tall full-page screenshot of a URL so the assemble stage can SCROLL
down it on screen — making the visuals match exactly what the narration covers
(the actual announcement / leaderboard / GitHub model card / article).

Playwright is an OPTIONAL dependency: it's imported lazily and every failure is
swallowed (returns None) so the pipeline gracefully falls back to charts / AI
images when Playwright is missing or a page blocks headless browsers.
"""
from __future__ import annotations

from pathlib import Path

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
_COOKIE = ["#onetrust-accept-btn-handler", "button:has-text('Accept all')",
           "button:has-text('Accept')", "button:has-text('Agree')",
           "button:has-text('I Accept')", "button:has-text('Allow all')",
           "[aria-label='Accept']", "button:has-text('Got it')"]


def capture(url: str, out_png: str, *, width: int = 1366, scale: int = 2,
            max_height_px: int = 16000, timeout_ms: int = 60000) -> str | None:
    """Full-page screenshot of `url` → out_png (cached). Returns path or None.

    The image is a tall PNG (width*scale wide) cropped to `max_height_px` output
    pixels so a single page can't produce a multi-hundred-megapixel bomb.
    """
    out = Path(out_png)
    if out.exists() and out.stat().st_size > 12000:
        return str(out)                      # cached from a previous run
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return None
    tmp = str(out) + ".full.png"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-gpu"])
            ctx = b.new_context(viewport={"width": width, "height": 900},
                                device_scale_factor=scale, user_agent=_UA, locale="en-US")
            pg = ctx.new_page()
            pg.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            pg.wait_for_timeout(2200)
            for sel in _COOKIE:                       # best-effort consent dismiss
                try:
                    pg.locator(sel).first.click(timeout=900)
                    break
                except Exception:
                    pass
            try:                                      # nudge lazy-loaded content in
                h = int(pg.evaluate("document.body.scrollHeight") or 900)
            except Exception:
                h = 900
            y = 0
            while y < min(h, 16000):
                pg.evaluate(f"window.scrollTo(0,{y})")
                pg.wait_for_timeout(110)
                y += 800
            pg.evaluate("window.scrollTo(0,0)")
            pg.wait_for_timeout(500)
            pg.screenshot(path=tmp, full_page=True)
            b.close()
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(tmp).convert("RGB")
        if im.height > max_height_px:
            im = im.crop((0, 0, im.width, max_height_px))
        im.save(out)
        Path(tmp).unlink(missing_ok=True)
        if out.exists() and out.stat().st_size > 8000:
            return str(out)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        return None
    return None
