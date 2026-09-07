import sys
sys.stdout.reconfigure(encoding="utf-8")
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
from pathlib import Path

def thumb(src, dst, w=820, maxh=1500):
    im = Image.open(src).convert("RGB")
    r = w / im.width
    im = im.resize((w, int(im.height * r)))
    if im.height > maxh:
        im = im.crop((0, 0, w, maxh))
    im.save(dst)
    print(dst, "<-", Path(src).name, im.size)

thumb("data/_research_assets/_shots/github_glm.png", "data/_pv_github.png")
thumb("data/_research_assets/_shots/venturebeat_glm.png", "data/_pv_vb.png")
thumb("data/_research_assets/fable/anthropic_benchmark_table.png", "data/_pv_anth.png")
thumb("data/_research_assets/glm/glm52_bench.png", "data/_pv_glm.png")
