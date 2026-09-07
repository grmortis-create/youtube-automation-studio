"""Seed the kids-songs channel ("Little Stars") + a Claude-authored song, and
optionally render it end-to-end to prove the fully-generated kids pipeline.

  python scripts/seed_kids.py            # create channel + video (Claude lyrics)
  python scripts/seed_kids.py --render   # ...and render the demo video inline

The song below is HAND-WRITTEN by Claude (the smart model) and injected via
Video.meta["song_plan"], so the pipeline uses it VERBATIM — no free LLM involved.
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

# stages emit emoji/unicode (▶ 🎬 🎵 …); make the Windows console tolerate them.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CHARACTERS = ("Lulu the curious bunny (soft white fur, little pink bow) and Bo the giggly brown bear, "
              "soft rounded 2D cartoon characters, bright pastel colors, big friendly eyes, thick clean outlines")

# ── Claude-authored song (used verbatim via meta['song_plan']) ──────────────
SONG_PLAN = {
    "title": "Sing the Rainbow with Lulu & Bo",
    "style": ("happy upbeat children's nursery rhyme, ukulele, glockenspiel, hand claps, "
              "cheerful kids choir, major key, ~96 bpm, wholesome, clear sweet vocals"),
    "theme": "A cheerful sing-along that teaches little ones the colors of the rainbow.",
    "lyrics": (
        "[Intro]\nHello friends, let's sing today,\nA rainbow's coming out to play!\n\n"
        "[Chorus]\nRed, orange, yellow, green,\nBlue and purple in between!\n"
        "Sing the rainbow, you and me,\nUp so high for all to see!\n\n"
        "[Verse]\nRed is an apple, red is a rose,\nRed is the color on my little toes!\n"
        "Orange is a pumpkin, yellow is the sun,\nShining down on everyone!\n\n"
        "[Chorus]\nRed, orange, yellow, green,\nBlue and purple in between!\n"
        "Sing the rainbow, you and me,\nUp so high for all to see!\n\n"
        "[Verse]\nGreen is the grass and the leaves on the tree,\nGreen is a frog hopping happily!\n"
        "Blue is the sky and the deep blue sea,\nBlue is a whale waving hello to me!\n\n"
        "[Bridge]\nPurple is a flower, purple is a plum,\nNow we've sung them, every one!\n\n"
        "[Chorus]\nRed, orange, yellow, green,\nBlue and purple in between!\n"
        "Sing the rainbow, you and me,\nUp so high for all to see!\n\n"
        "[Outro]\nSing the rainbow, you and me,\nThanks for singing, one two three!"
    ),
    "scenes": [
        {"line": "Hello friends, let's sing today, a rainbow's coming out to play!",
         "visual": f"{CHARACTERS}, waving happily in a sunny green meadow as a big bright rainbow arcs across the sky",
         "keywords": ["rainbow", "meadow"]},
        {"line": "Red, orange, yellow, green, blue and purple in between!",
         "visual": f"{CHARACTERS}, dancing under a giant glowing rainbow, each color sparkling in order",
         "keywords": ["rainbow", "colors"]},
        {"line": "Red is an apple, red is a rose, red is the color on my little toes!",
         "visual": f"Lulu the bunny holding a shiny red apple beside red roses, giggling, bright red accents, {CHARACTERS}",
         "keywords": ["apple", "rose"]},
        {"line": "Orange is a pumpkin, yellow is the sun, shining down on everyone!",
         "visual": f"Bo the bear with a smiling orange pumpkin and a big cheerful yellow sun overhead, {CHARACTERS}",
         "keywords": ["pumpkin", "sun"]},
        {"line": "Green is the grass and the leaves on the tree, green is a frog hopping happily!",
         "visual": f"a friendly green frog hopping on green grass under a leafy tree while {CHARACTERS} clap along",
         "keywords": ["frog", "grass"]},
        {"line": "Blue is the sky and the deep blue sea, blue is a whale waving hello to me!",
         "visual": f"a gentle smiling blue whale waving a fin in a calm blue sea under a blue sky, {CHARACTERS} on the shore",
         "keywords": ["whale", "sea"]},
        {"line": "Purple is a flower, purple is a plum, now we've sung them, every one!",
         "visual": f"{CHARACTERS} cheering in a field of purple flowers holding a purple plum, confetti of colors",
         "keywords": ["flower", "plum"]},
        {"line": "Sing the rainbow, you and me, thanks for singing, one two three!",
         "visual": f"{CHARACTERS} waving goodbye under a full rainbow, big friendly smiles, sparkles",
         "keywords": ["rainbow", "wave"]},
    ],
    "tags": ["kids songs", "nursery rhymes", "rainbow song", "colors for kids", "learn colors",
             "sing along", "toddler songs", "preschool"],
    "hashtags": ["#kids", "#nurseryrhymes", "#kidssongs"],
    "description": ("Sing the Rainbow with Lulu & Bo! A bright, gentle sing-along that helps toddlers and "
                    "preschoolers learn the colors of the rainbow — red, orange, yellow, green, blue and purple. "
                    "Clap along, sing every color, and join Lulu the bunny and Bo the bear!"),
    "thumbnail_text": "SING THE RAINBOW",
    "thumbnail_prompt": (f"bright wholesome 2D cartoon, {CHARACTERS}, dancing under a huge colorful rainbow, "
                         "pastel colors, cheerful, child-friendly, no text"),
}


def ensure_channel() -> int:
    with session_scope() as s:
        ch = s.exec(select(Channel).where(Channel.name == "Little Stars")).first()
        if ch is None:
            ch = Channel(
                name="Little Stars",
                niche="Kids Songs & Nursery Rhymes",
                description="Original sing-along songs and animation for toddlers and preschoolers.",
                kind="kids_song",
                persona="warm, gentle, cheerful children's song voice",
                target_audience="toddlers & preschoolers (ages 2-6) and their parents",
                default_voice="en-US-AnaNeural",  # edge-tts child voice for the free sing-along
                visual_style=("bright 2D cartoon, soft rounded shapes, pastel colors, thick clean outlines, "
                              "wholesome, cheerful, Pixar-lite"),
                cadence_per_week=3,
                status=ChannelStatus.EXPERIMENTAL,
                concept="Evergreen nursery-rhyme + colors/counting songs with recurring characters Lulu & Bo.",
                settings={
                    "kids_style": "nursery",
                    "kids_scenes": 8,
                    "characters": CHARACTERS,
                    "image_priority": ["pollinations", "placeholder"],  # AI cartoon first
                    "auto_shorts": False,
                    "video_broll": False,
                },
            )
            s.add(ch)
            s.flush()
            s.refresh(ch)
        return ch.id


def get_or_create_video(channel_id: int) -> int:
    """Idempotent: reuse the demo song video if it already exists (re-runs don't
    pile up duplicates); always (re)attach the latest Claude-authored song_plan."""
    with session_scope() as s:
        v = s.exec(select(Video).where(Video.channel_id == channel_id,
                                       Video.topic == "The Colors of the Rainbow")
                   .order_by(Video.id.desc())).first()  # type: ignore[union-attr]
        if v is None:
            v = Video(channel_id=channel_id, topic="The Colors of the Rainbow", fmt="long",
                      status=VideoStatus.IDEA, meta={"song_plan": SONG_PLAN, "publish": False})
            s.add(v)
        else:
            meta = dict(v.meta or {})
            meta["song_plan"] = SONG_PLAN
            v.meta = meta
            v.status = VideoStatus.IDEA
            s.add(v)
        s.flush()
        s.refresh(v)
        return v.id


async def render(video_id: int) -> None:
    with session_scope() as s:
        v = s.get(Video, video_id)
        ch = s.get(Channel, v.channel_id)
        job = Job(type=JobType.PIPELINE, title="kids demo", channel_id=ch.id, video_id=v.id,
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
    print(f"=== KIDS PIPELINE for video {video_id}: {v.topic} ===")
    await orchestrator.run_pipeline(ctx)

    with session_scope() as s:
        fv = s.get(Video, video_id)
        print("\n=== RESULT ===")
        print("title       :", fv.title)
        print("status      :", fv.status)
        print("duration    :", fv.duration_sec, "s")
        print("video_path  :", fv.video_path)
        print("thumbnail   :", fv.thumbnail_path)
        out = fv.video_path
        ok = bool(out and Path(out).exists() and Path(out).stat().st_size > 5000)
        print("RENDER OK    :", ok)


def main() -> None:
    init_db()
    ensure_loaded()
    cid = ensure_channel()
    vid = get_or_create_video(cid)
    print(f"channel_id={cid}  video_id={vid}  (Claude-authored song attached)")
    if "--render" in sys.argv:
        asyncio.run(render(vid))


if __name__ == "__main__":
    main()
