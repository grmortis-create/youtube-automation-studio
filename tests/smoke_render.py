"""Smoke test for the render core: image gen -> ken burns -> slideshow + burned captions.
Run: python tests/smoke_render.py
"""
import sys as _sys  # UTF-8 stdout: a Windows cp1252 console turns one emoji
for _s in (_sys.stdout, _sys.stderr):  # into a UnicodeEncodeError at the last line
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.providers.image import PlaceholderImage          # noqa: E402
from app.services import ffmpeg, subtitles                # noqa: E402

OUT = ROOT / "data" / "outputs" / "_smoke"
OUT.mkdir(parents=True, exist_ok=True)

img = PlaceholderImage()
imgs = []
for i, p in enumerate(["a glowing ancient mystery", "a cosmic unexplained event"]):
    fp = str(OUT / f"img_{i}.png")
    img.generate(p, fp, width=1280, height=720, seed=i)
    imgs.append(fp)
print("images:", imgs)

# fake word timings spanning 4s for the caption track
words = []
sentence = "This is a synced caption test for the render engine".split()
t = 0.0
for w in sentence:
    words.append({"word": w, "start": t, "end": t + 0.4})
    t += 0.4
ass = subtitles.build_ass(words, str(OUT / "caps.ass"), width=1280, height=720, style="long")
print("ass:", ass)

audio = ffmpeg.make_silence(4.0, str(OUT / "silence.m4a"))
out = str(OUT / "smoke.mp4")
ffmpeg.render_slideshow(imgs, [2.0, 2.0], audio, out,
                        size=(1280, 720), fps=24, ass=ass, workdir=str(OUT / "wd"))
dur = ffmpeg.media_duration(out)
size = Path(out).stat().st_size
print(f"RENDER OK -> {out}  duration={dur:.2f}s  size={size} bytes")
assert Path(out).exists() and size > 1000 and dur > 3.0, "render produced no/short video"
print("SMOKE PASS")
