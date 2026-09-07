"""End-to-end pipeline smoke test (no web layer, no upload).
Drives Script -> Voice -> Assets -> Assemble -> Thumbnail -> Upload(skipped)
directly via the orchestrator and asserts real artefacts were produced.

Run: python tests/smoke_pipeline.py [long|short] ["optional topic"]
"""
import sys as _sys  # UTF-8 stdout: a Windows cp1252 console turns one emoji
for _s in (_sys.stdout, _sys.stderr):  # into a UnicodeEncodeError at the last line
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import OUTPUTS_DIR, settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.events import bus  # noqa: E402
from app.models import Channel, Job, JobType, Video, VideoStatus  # noqa: E402
from app.pipeline import orchestrator  # noqa: E402
from app.pipeline.base import PipelineContext  # noqa: E402
from app.providers.base import ensure_loaded  # noqa: E402

FMT = sys.argv[1] if len(sys.argv) > 1 else "short"
TOPIC = sys.argv[2] if len(sys.argv) > 2 else "What If the Internet Disappeared for One Year?"


def emit(*, level="info", stage="", message="", data=None, progress=None):
    p = f" [{progress:.0%}]" if progress is not None else ""
    print(f"  · {level:7s} {stage:10s}{p} {message}")


async def main():
    init_db()
    ensure_loaded()
    with session_scope() as s:
        ch = s.exec(__import__("sqlmodel").select(Channel)).first()
        if not ch:
            ch = Channel(name="Test", niche="What If / Hypothetical Scenarios",
                         visual_style="dark cinematic, high-contrast", default_voice=settings.get("default_voice"))
            s.add(ch); s.flush(); s.refresh(ch)
        v = Video(channel_id=ch.id, topic=TOPIC, fmt=FMT, status=VideoStatus.IDEA,
                  meta={"publish": False})
        s.add(v); s.flush(); s.refresh(v)
        job = Job(type=JobType.PIPELINE, title="smoke", channel_id=ch.id, video_id=v.id, params={"publish": False})
        s.add(job); s.flush(); s.refresh(job)
        s.expunge(v); s.expunge(ch); s.expunge(job)
        vid = v.id

    workdir = OUTPUTS_DIR / f"video_{vid}"
    workdir.mkdir(parents=True, exist_ok=True)
    ctx = PipelineContext(job=job, video=v, channel=ch, settings=settings,
                          workdir=workdir, emit=emit, cancelled=lambda: False)
    print(f"=== PIPELINE ({FMT}) for video {vid}: {TOPIC} ===")
    await orchestrator.run_pipeline(ctx)

    with session_scope() as s:
        fv = s.get(Video, vid)
        print("\n=== RESULT ===")
        print("status      :", fv.status)
        print("duration    :", fv.duration_sec, "s")
        print("video_path  :", fv.video_path)
        print("short_path  :", fv.short_path)
        print("thumbnail   :", fv.thumbnail_path)
        out = fv.short_path if FMT == "short" else fv.video_path
        assert out and Path(out).exists() and Path(out).stat().st_size > 5000, f"no rendered video at {out}"
        assert fv.thumbnail_path and Path(fv.thumbnail_path).exists(), "no thumbnail"
    print("\nSMOKE PIPELINE PASS ✅")


if __name__ == "__main__":
    asyncio.run(main())
