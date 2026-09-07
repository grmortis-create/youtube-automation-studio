"""Ingest the multi-agent idea library (data/research/ideas_*.json) into the DB:
creates one Channel per theme and ResearchTopic rows (one per idea).

    python scripts/ingest_ideas.py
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
from app.models import Channel, ChannelStatus, ResearchTopic  # noqa: E402


def _opportunity(trend, comp) -> float:
    try:
        return round(float(trend) * (1 - float(comp) / 120.0), 1)
    except Exception:
        return 0.0


def main() -> None:
    init_db()
    files = sorted(glob.glob(str(RESEARCH_DIR / "ideas_*.json")))
    if not files:
        print("No idea files found in", RESEARCH_DIR)
        return
    total_topics = 0
    for fp in files:
        try:
            data = json.loads(Path(fp).read_text("utf-8"))
        except Exception as e:
            print(f"! skip {Path(fp).name}: {e}")
            continue
        ch = data.get("channel", {}) or {}
        niche = ch.get("niche") or data.get("theme") or Path(fp).stem
        ideas = data.get("ideas", []) or []

        with session_scope() as s:
            channel = s.exec(select(Channel).where(Channel.niche == niche)).first()
            if not channel:
                channel = Channel(
                    name=ch.get("name", f"{niche} Channel"), niche=niche,
                    concept=ch.get("concept", ""), persona=ch.get("persona", ""),
                    visual_style=ch.get("visual_style", "cinematic, high-contrast"),
                    target_audience=ch.get("target_audience", ""),
                    status=ChannelStatus.EXPERIMENTAL, default_voice=settings.get("default_voice"),
                    trial_target_videos=8)
                s.add(channel); s.flush(); s.refresh(channel)
            cid = channel.id
            existing = {t.title for t in s.exec(select(ResearchTopic).where(ResearchTopic.channel_id == cid)).all()}

            added = 0
            for idea in ideas:
                title = (idea.get("title") or "").strip()
                if not title or title in existing:
                    continue
                trend = idea.get("trend_score", 70)
                comp = idea.get("competition", 40)
                s.add(ResearchTopic(
                    channel_id=cid, title=title, angle=idea.get("angle", ""),
                    rationale=idea.get("why_viral", ""), keywords=idea.get("keywords", []) or [],
                    fmt="long", trend_score=float(trend or 0), competition=float(comp or 0),
                    opportunity=_opportunity(trend, comp), source="idea-library", status="suggested",
                    meta={
                        "hook": idea.get("hook", ""),
                        "outline": idea.get("outline", []),
                        "thumbnail_text": idea.get("thumbnail_text", ""),
                        "thumbnail_concept": idea.get("thumbnail_concept", ""),
                        "comment_driver": idea.get("comment_driver", ""),
                        "est_minutes": idea.get("est_minutes", 10),
                    }))
                existing.add(title)
                added += 1
            total_topics += added
            print(f"  [{cid}] {niche}: +{added} ideas (channel '{channel.name}')")

    print(f"\nIngested {total_topics} video ideas across {len(files)} channels.")
    with session_scope() as s:
        chans = s.exec(select(Channel)).all()
        print("Portfolio now:", ", ".join(f"{c.niche}" for c in chans))


if __name__ == "__main__":
    main()
