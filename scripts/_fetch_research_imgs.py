import sys, io
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
import httpx
from PIL import Image
from pathlib import Path

OUT = Path("data/_research_assets")
OUT.mkdir(parents=True, exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

IMGS = [
  ("fable", "anthropic_benchmark_table", "https://www-cdn.anthropic.com/images/4zrzovbb/website/1e65982497d7d4891219ed0e83141625a291b860-2600x2870.png"),
  ("fable", "fable5_hero", "https://www-cdn.anthropic.com/images/4zrzovbb/website/b7055119423427c40a0e4d84054aed17682b50a2-2880x1620.png"),
  ("fable", "aa_intelligence_index", "https://cdn.sanity.io/images/6vfeftx9/articles/b83d3dbd49287633d6767d9db8186fbde97c3ccc-4636x5984.png"),
  ("fable", "aa_fable5_compare", "https://cdn.sanity.io/images/6vfeftx9/articles/4d6433f1506419445d8ccb3d8f7c93ea31153ec6-4636x1952.png"),
  ("fable", "claude_logo", "https://upload.wikimedia.org/wikipedia/commons/0/06/Claude_AI_logo.png"),
  ("gpt", "gpt56_terminalbench_officechai", "https://i0.wp.com/officechai.com/wp-content/uploads/2026/06/image-61.png"),
  ("gpt", "metr_cheating", "https://the-decoder.com/wp-content/uploads/2026/05/metr_mythos.jpg"),
  ("gpt", "gpt56_sol_header", "https://thurrott-assets.nyc3.digitaloceanspaces.com/web/wp-content/uploads/sites/2/2026/06/OpenAI-GPT-5.6-Sol.jpg"),
  ("gpt", "gpt56_release", "https://cybersecuritynews.com/wp-content/uploads/2026/06/Chatgpt-5.6-release.webp"),
  ("glm", "glm52_bench", "https://raw.githubusercontent.com/zai-org/GLM-5/refs/heads/main/resources/bench_52.png"),
  ("glm", "glm52_bench_lh", "https://raw.githubusercontent.com/zai-org/GLM-5/refs/heads/main/resources/bench_52_lh.png"),
  ("glm", "glm5_realworld", "https://raw.githubusercontent.com/zai-org/GLM-5/refs/heads/main/resources/realworld_bench.png"),
  ("glm", "glm5_vending", "https://raw.githubusercontent.com/zai-org/GLM-5/refs/heads/main/resources/vending_bench.png"),
  ("glm", "glm52_hf_blog", "https://cdn-uploads.huggingface.co/production/uploads/67066ea38a79951d7b8d4195/2w_Hx2JZ2eZFJPoVgggvu.png"),
  ("glm", "aa_glm52_openweights", "https://cdn.sanity.io/images/6vfeftx9/articles/56965667c984b44ae4188c53f6eac28d2f52ed9b-4512x1968.png"),
  ("glm", "aa_glm52_cost", "https://cdn.sanity.io/images/6vfeftx9/articles/02808927b38ad45932bb0409bc1e723380fe3ce1-4640x4304.png"),
  ("glm", "zhipu_logo", "https://upload.wikimedia.org/wikipedia/commons/thumb/6/62/Zhipu_AI.png/250px-Zhipu_AI.png"),
  ("h2h", "labellerr_terminal", "https://storage.googleapis.com/labellerr-cdn/%20%201%20glm5.2/terminal.webp"),
  ("h2h", "labellerr_throughput", "https://storage.googleapis.com/labellerr-cdn/%20%201%20glm5.2/throughput.webp"),
  ("h2h", "latent_glm_coding", "https://substackcdn.com/image/fetch/$s_!tOcj!,w_1456,c_limit,f_auto,q_auto:good,fl_progressive:steep/https%3A%2F%2Fsubstack-post-media.s3.amazonaws.com%2Fpublic%2Fimages%2F2c75ad4c-83e2-4317-8cf0-276d3cab6e59_1226x1830.png"),
  ("h2h", "latent_glm_frontend", "https://substackcdn.com/image/fetch/$s_!nXju!,w_1456,c_limit,f_auto,q_auto:good,fl_progressive:steep/https%3A%2F%2Fsubstack-post-media.s3.amazonaws.com%2Fpublic%2Fimages%2Ffc4c7eb3-6da0-4e3b-8a5f-5ef1bf3e441f_1208x1726.png"),
  ("h2h", "interconnects_glm_agent", "https://substackcdn.com/image/fetch/$s_!xhhJ!,w_1456,c_limit,f_auto,q_auto:good,fl_progressive:steep/https%3A%2F%2Fsubstack-post-media.s3.amazonaws.com%2Fpublic%2Fimages%2F7074458b-82aa-4658-95bb-9315549abb7f_4239x2799.png"),
]

ok, bad = [], []
with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": UA}) as c:
    for cat, label, url in IMGS:
        try:
            r = c.get(url)
            r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)); im.load()
            w, h = im.size
            if w < 150 or h < 100:
                bad.append((label, f"too small {w}x{h}")); print(f"SKIP {label} {w}x{h}"); continue
            d = OUT / cat; d.mkdir(exist_ok=True)
            outp = d / f"{label}.png"
            im.convert("RGB").save(outp)
            ok.append((cat, label, f"{w}x{h}"))
            print(f"OK  {cat}/{label}  {w}x{h}")
        except Exception as e:
            bad.append((label, str(e)[:80])); print(f"ERR {label}: {str(e)[:80]}")

print(f"\n{len(ok)} ok, {len(bad)} failed")
