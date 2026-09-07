import sys
sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path
from playwright.sync_api import sync_playwright
from PIL import Image

URLS = [
    ("github_glm", "https://github.com/zai-org/GLM-5"),
    ("venturebeat_glm", "https://venturebeat.com/technology/z-ais-open-weights-glm-5-2-beats-gpt-5-5-on-multiple-long-horizon-coding-benchmarks-for-1-6th-the-cost"),
]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
OUT = Path("data/_research_assets/_shots")
OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--no-sandbox"])
    for name, url in URLS:
        try:
            ctx = b.new_context(viewport={"width": 1366, "height": 900},
                                device_scale_factor=2, user_agent=UA, locale="en-US")
            pg = ctx.new_page()
            pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            pg.wait_for_timeout(2000)
            for sel in ["#onetrust-accept-btn-handler", "button:has-text('Accept')",
                        "button:has-text('Agree')", "button:has-text('I Accept')"]:
                try:
                    pg.locator(sel).first.click(timeout=1000)
                    break
                except Exception:
                    pass
            h = pg.evaluate("document.body.scrollHeight") or 900
            y = 0
            while y < min(h, 12000):
                pg.evaluate(f"window.scrollTo(0,{y})"); pg.wait_for_timeout(120); y += 800
            pg.evaluate("window.scrollTo(0,0)"); pg.wait_for_timeout(500)
            outp = OUT / f"{name}.png"
            pg.screenshot(path=str(outp), full_page=True)
            im = Image.open(outp)
            print(f"OK {name}: {im.size}  {outp.stat().st_size//1024}KB")
            ctx.close()
        except Exception as e:
            print(f"ERR {name}: {type(e).__name__} {str(e)[:160]}")
    b.close()
