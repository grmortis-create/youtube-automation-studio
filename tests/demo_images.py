"""Demo the real (Pollinations) image generator + regenerate video_4 thumbnail."""
import sys as _sys  # UTF-8 stdout: a Windows cp1252 console turns one emoji
for _s in (_sys.stdout, _sys.stderr):  # into a UnicodeEncodeError at the last line
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import asyncio, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import OUTPUTS_DIR, settings
from app.db import init_db, session_scope
from app.models import Channel, Video
from app.providers.base import ensure_loaded, pick
from app.pipeline.base import PipelineContext
from app.pipeline.thumbnail import ThumbnailStage


def emit(*, level="info", stage="", message="", data=None, progress=None):
    print(f"  · {stage:9s} {message}")


async def main():
    init_db(); ensure_loaded()
    prov = pick("image", settings.get("image_priority"))
    print("selected image provider:", prov.name)

    # 1) a real 16:9 cinematic scene
    scene = str(OUTPUTS_DIR / "_demo_scene.jpg")
    prov.generate("a sweeping cinematic aerial of multiple volcanoes erupting across a dark continent at night, "
                  "glowing lava rivers, ash clouds, dramatic, photorealistic, 4k", scene, width=1280, height=720, seed=7)
    print("scene ->", scene, Path(scene).stat().st_size, "bytes")

    # 2) regenerate video_4 thumbnail with the real provider
    with session_scope() as s:
        v = s.get(Video, 4)
        if not v:
            print("no video 4; skipping thumbnail regen"); return
        ch = s.get(Channel, v.channel_id)
        s.expunge(v); s.expunge(ch)
    wd = OUTPUTS_DIR / f"video_{v.id}"
    ctx = PipelineContext(job=None, video=v, channel=ch, settings=settings, workdir=wd,
                          emit=emit, cancelled=lambda: False)
    await ThumbnailStage().run(ctx)
    with session_scope() as s:
        print("thumbnail ->", s.get(Video, 4).thumbnail_path)


if __name__ == "__main__":
    asyncio.run(main())
