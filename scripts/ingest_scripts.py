"""Turn Claude-authored full scripts (data/research/scripts/*.json) into
ready-to-render Videos (status SCRIPTED, with the script attached so the
pipeline renders them WITHOUT calling any runtime LLM).

    python scripts/ingest_scripts.py
"""
from __future__ import annotations

import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select  # noqa: E402

from app.config import RESEARCH_DIR, settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, Script, Video, VideoStatus  # noqa: E402

SCRIPTS_DIR = RESEARCH_DIR / "scripts"


def _niche_for_slug(slug: str) -> str | None:
    f = RESEARCH_DIR / f"ideas_{slug}.json"
    if f.exists():
        try:
            return (json.loads(f.read_text("utf-8")).get("channel") or {}).get("niche")
        except Exception:
            return None
    return None


def main() -> None:
    init_db()
    files = sorted(glob.glob(str(SCRIPTS_DIR / "*.json")))
    if not files:
        print("No script files in", SCRIPTS_DIR)
        return
    created = 0
    for fp in files:
        try:
            d = json.loads(Path(fp).read_text("utf-8"))
        except Exception as e:
            print(f"! skip {Path(fp).name}: {e}")
            continue
        script = d.get("script") or {}
        sections = script.get("sections") or []
        if not sections:
            print(f"! skip {Path(fp).name}: no sections")
            continue
        slug = d.get("slug", "")
        niche = d.get("channel_niche") or _niche_for_slug(slug)
        topic = d.get("topic") or script.get("title", "")

        with session_scope() as s:
            channel = None
            if niche:
                channel = s.exec(select(Channel).where(Channel.niche == niche)).first()
            if not channel:
                channel = s.exec(select(Channel)).first()
            cid = channel.id if channel else None
            # dedupe by title within channel
            dup = s.exec(select(Video).where(Video.channel_id == cid, Video.title == script.get("title"))).first()
            if dup:
                print(f"  = exists: {script.get('title')}")
                continue

            wc = sum(len((x.get("narration") or "").split()) for x in sections)
            v = Video(
                channel_id=cid, topic=topic, title=script.get("title", topic), fmt=d.get("fmt", "long"),
                status=VideoStatus.SCRIPTED, hook=script.get("hook", ""),
                description=script.get("description", ""), tags=script.get("tags", [])[:15],
                style=(channel.visual_style if channel else ""),
                privacy=settings.get("default_privacy", "private"),
                meta={
                    "script_json": script, "prewritten": True, "source": "claude",
                    "thumbnail_text": script.get("thumbnail_text", ""),
                    "thumbnail_prompt": script.get("thumbnail_prompt", ""),
                    "est_seconds": round(wc / 2.5, 1),
                })
            s.add(v); s.flush(); s.refresh(v)
            s.add(Script(
                video_id=v.id, title_options=script.get("title_options", []), hook=script.get("hook", ""),
                sections=sections, full_narration="\n\n".join(x.get("narration", "") for x in sections),
                description=script.get("description", ""), tags=script.get("tags", []),
                hashtags=script.get("hashtags", []), cta=script.get("cta", ""),
                word_count=wc, model_used="claude"))
            created += 1
            print(f"  + [{cid}] {script.get('title')}  ({len(sections)} sections · {wc} words · ~{wc/150:.1f} min)")

    print(f"\nCreated {created} ready-to-render Claude-written videos (status SCRIPTED).")


if __name__ == "__main__":
    main()
