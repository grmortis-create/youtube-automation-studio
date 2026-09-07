import sys, io
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
import httpx
from PIL import Image
Image.MAX_IMAGE_PIXELS = None
from pathlib import Path

OUT = Path("data/_research_assets")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

IMGS = [
  # Cursor
  ("cursor", "cursor_logo", "https://raw.githubusercontent.com/lobehub/lobe-icons/master/packages/static-png/light/cursor.png"),
  ("cursor", "cursor20_hero", "https://ptht05hbb1ssoooe.public.blob.vercel-storage.com/assets/blog/2-0-0.png"),
  ("cursor", "cursor20_agents", "https://ptht05hbb1ssoooe.public.blob.vercel-storage.com/assets/blog/2-0-1.jpg"),
  ("cursor", "composer2_bench_price", "https://media.datacamp.com/cms/fe45e1faebced630d19612030f45101e.png"),
  ("cursor", "composer_generations", "https://media.datacamp.com/cms/a3821199b9a8522b62c4eccc652dd544.png"),
  ("cursor", "cursor_model_dropdown", "https://media.datacamp.com/cms/b2d6f8e3520bef066cb8ea837b0b12a0.png"),
  # Codex + Claude Code
  ("codex", "codex_hero", "https://images.ctfassets.net/kftzwdyauwt9/128kENspr4S1MJF0W63MFc/23ad72e043f5688bc7e8dc8f93894397/Codex_Hero_Car_Art_16.9.png?w=1600&h=900&fit=fill"),
  ("codex", "gpt55_hero", "https://images.ctfassets.net/kftzwdyauwt9/2Bh47W4cA48dvG5FbDtNQH/5897109fb0de6fc3125c0c35c4f60001/Hero_Art_Card_16x9.jpg?w=1600&h=900&fit=fill"),
  ("codex", "opus48_bench", "https://www-cdn.anthropic.com/images/4zrzovbb/website/a9007019094f217e98cb8261a2765d7646c01708-2600x1392.png"),
  ("codex", "opus48_hero", "https://www-cdn.anthropic.com/images/4zrzovbb/website/0eaa0ed2dce9810169112e1c77de2585fcf1f5c2-2880x1620.jpg"),
  # Coding-agent leaderboards
  ("agents", "swebench_verified_og", "https://llm-stats.com/api/og/benchmark/swe-bench-verified"),
  ("agents", "terminalbench_og", "https://llm-stats.com/api/og/benchmark/terminal-bench-2"),
  ("agents", "morphllm_best_agents", "https://www.morphllm.com/images/best-ai-coding-agents-2026.png"),
  ("agents", "morphllm_swebench_pro", "https://www.morphllm.com/images/swe-bench-pro.jpg"),
  ("agents", "vals_swebench", "https://www.vals.ai/og.jpg"),
  # Kimi K2.6
  ("kimi", "kimi_banner", "https://raw.githubusercontent.com/MoonshotAI/Kimi-K2/main/figures/banner.png"),
  ("kimi", "kimi_logo", "https://github.com/MoonshotAI/Kimi-K2/raw/main/figures/kimi-logo.png"),
  ("kimi", "kimi26_bench1", "https://kimi-file.moonshot.cn/prod-chat-kimi/kfs/4/2/2026-04-20/1d7j1727f2ena623likig"),
  ("kimi", "kimi26_bench2", "https://kimi-file.moonshot.cn/prod-chat-kimi/kfs/4/2/2026-04-20/1d7j16siav1fc641arbr0"),
  ("kimi", "kimi26_agentic", "https://kimi-file.moonshot.cn/prod-chat-kimi/kfs/4/2/2026-04-20/1d7j305qav1fc641b5670"),
  ("kimi", "glm52_compare", "https://cdn-uploads.huggingface.co/production/uploads/67066ea38a79951d7b8d4195/Ldcz9AqNEaCqWPwNXfCmS.png"),
  ("kimi", "glm52_longhorizon", "https://cdn-uploads.huggingface.co/production/uploads/67066ea38a79951d7b8d4195/grPxoFi2PIFnuUnlW1zNK.webp"),
]

ok, bad = 0, []
with httpx.Client(follow_redirects=True, timeout=40, headers={"User-Agent": UA}) as c:
    for cat, label, url in IMGS:
        try:
            r = c.get(url); r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)); im.load()
            w, h = im.size
            if w < 150 or h < 80:
                bad.append((label, f"small {w}x{h}")); print("SKIP", label, f"{w}x{h}"); continue
            d = OUT / cat; d.mkdir(parents=True, exist_ok=True)
            im.convert("RGB").save(d / f"{label}.png")
            ok += 1; print(f"OK  {cat}/{label}  {w}x{h}")
        except Exception as e:
            bad.append((label, str(e)[:70])); print("ERR", label, str(e)[:70])
print(f"\n{ok} ok, {len(bad)} failed")
