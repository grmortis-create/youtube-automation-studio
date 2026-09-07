import sys
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "https://www.anthropic.com/news/claude-fable-5-mythos-5"
out = Path("data/_research_assets/_shot_test.png")
out.parent.mkdir(parents=True, exist_ok=True)

try:
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        pg.goto(URL, wait_until="domcontentloaded", timeout=45000)
        pg.wait_for_timeout(2500)
        pg.screenshot(path=str(out), full_page=True)
        b.close()
    from PIL import Image
    im = Image.open(out)
    print("SHOT OK dims:", im.size, "bytes:", out.stat().st_size)
except Exception as e:
    print("SHOT FAILED:", type(e).__name__, str(e)[:200])
