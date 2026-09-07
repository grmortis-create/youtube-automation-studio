"""Seed the AI-news channel ("The AI Brief") and render a LIVE demo: the studio
fetches real current AI news, writes a grounded roundup script, pulls real article
images + AI/stock visuals, and renders a finished video.

  python scripts/seed_ai_news.py            # create channel + video
  python scripts/seed_ai_news.py --render   # ...and render the live demo inline
"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import OUTPUTS_DIR, settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, ChannelStatus, Job, JobType, Video, VideoStatus  # noqa: E402
from app.pipeline import orchestrator  # noqa: E402
from app.pipeline.base import PipelineContext  # noqa: E402
from app.providers.base import ensure_loaded  # noqa: E402
from sqlmodel import select  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def ensure_channel() -> int:
    with session_scope() as s:
        ch = s.exec(select(Channel).where(Channel.name == "The AI Brief")).first()
        if ch is None:
            ch = Channel(
                name="The AI Brief",
                niche="AI & Tech News",
                description="Your fast, daily roundup of the biggest AI news — grounded in real sources.",
                kind="news",
                persona="sharp, fast, confident AI-news host; accurate and lightly opinionated",
                target_audience="US tech enthusiasts, founders, developers, AI-curious professionals",
                default_voice="en-US-GuyNeural",
                visual_style="sleek futuristic tech, dark editorial, neon-blue accents, clean, high-contrast",
                cadence_per_week=7,
                status=ChannelStatus.EXPERIMENTAL,
                concept="Daily AI-news roundups grounded in live sources — high-RPM US tech niche.",
                settings={
                    "image_priority": ["pexels", "pollinations", "placeholder"],
                    "auto_shorts": True,
                },
            )
            s.add(ch)
            s.flush()
            s.refresh(ch)
        return ch.id


def get_or_create_video(channel_id: int) -> int:
    with session_scope() as s:
        v = s.exec(select(Video).where(Video.channel_id == channel_id,
                                       Video.status == VideoStatus.IDEA)
                   .order_by(Video.id.desc())).first()  # type: ignore[union-attr]
        if v is None:
            v = Video(channel_id=channel_id, topic="AI news roundup", fmt="long",
                      status=VideoStatus.IDEA, meta={"publish": False})
            s.add(v)
            s.flush()
            s.refresh(v)
        return v.id


async def render(video_id: int) -> None:
    with session_scope() as s:
        v = s.get(Video, video_id)
        ch = s.get(Channel, v.channel_id)
        job = Job(type=JobType.PIPELINE, title="ai-news demo", channel_id=ch.id, video_id=v.id,
                  params={"publish": False})
        s.add(job)
        s.flush()
        s.refresh(job)
        s.expunge(v)
        s.expunge(ch)
        s.expunge(job)

    def emit(*, level="info", stage="", message="", data=None, progress=None):
        p = f" [{progress:.0%}]" if progress is not None else ""
        print(f"  · {level:7s} {stage:9s}{p} {message}")

    workdir = OUTPUTS_DIR / f"video_{video_id}"
    workdir.mkdir(parents=True, exist_ok=True)
    ctx = PipelineContext(job=job, video=v, channel=ch, settings=settings,
                          workdir=workdir, emit=emit, cancelled=lambda: False)
    print(f"=== AI-NEWS PIPELINE (LIVE) for video {video_id} ===")
    await orchestrator.run_pipeline(ctx)

    with session_scope() as s:
        fv = s.get(Video, video_id)
        print("\n=== RESULT ===")
        print("title      :", fv.title)
        print("status     :", fv.status)
        print("duration   :", fv.duration_sec, "s")
        print("video_path :", fv.video_path)
        print("thumbnail  :", fv.thumbnail_path)
        print("--- description (first 600 chars, shows real source links) ---")
        print((fv.description or "")[:600])
        out = fv.video_path
        print("RENDER OK   :", bool(out and Path(out).exists() and Path(out).stat().st_size > 5000))


def main() -> None:
    init_db()
    ensure_loaded()
    cid = ensure_channel()
    vid = get_or_create_video(cid)
    print(f"channel_id={cid}  video_id={vid}  (kind=news, live-grounded)")
    if "--render" in sys.argv:
        asyncio.run(render(vid))


if __name__ == "__main__":
    main()
