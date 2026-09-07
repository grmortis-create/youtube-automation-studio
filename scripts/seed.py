"""Seed a multi-channel portfolio from the researched playbook.

Creates the top-pick channel plus each researched ALTERNATIVE niche as an
"experimental" concept so the portfolio manager can A/B them and keep/scale the
winners while pivoting/killing the rest.

    python scripts/seed.py            # create the portfolio
    python scripts/seed.py --topics   # also generate starter topic ideas per channel
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.knowledge.playbook import niche_alternatives, niche_top_pick  # noqa: E402
from app.models import Channel, ChannelStatus  # noqa: E402

_PERSONA = {
    "default": "calm, confident, suspenseful documentary narrator",
    "Psychology": "warm, insightful, slightly provocative explainer",
    "History": "measured, dramatic storyteller",
    "Stoicism": "grounded, reassuring, philosophical mentor",
}
_VISUAL = {
    "default": "dark cinematic, high-contrast, dramatic lighting, atmospheric",
    "Psychology": "clean modern, warm tones, human-focused, minimal",
    "History": "moody, sepia, archival, cinematic, dramatic shadows",
    "Stoicism": "serene, classical, marble and dusk tones, cinematic",
}


def _persona_for(name: str) -> tuple[str, str]:
    for key in ("Psychology", "History", "Stoicism"):
        if key.lower() in name.lower():
            return _PERSONA[key], _VISUAL[key]
    return _PERSONA["default"], _VISUAL["default"]


def _ensure_channel(s, name, niche, concept, persona, visual, default=False):
    existing = s.exec(select(Channel).where(Channel.niche == niche)).first()
    if existing:
        return existing, False
    c = Channel(name=name, niche=niche, concept=concept, persona=persona, visual_style=visual,
                status=ChannelStatus.EXPERIMENTAL, is_default=default,
                default_voice=settings.get("default_voice"), trial_target_videos=8)
    s.add(c); s.flush(); s.refresh(c)
    return c, True


def main(with_topics: bool = False) -> None:
    init_db()
    created = []
    with session_scope() as s:
        top = niche_top_pick()
        name = top.get("name", "What If / Hypothetical Scenarios")
        persona, visual = _persona_for(name)
        c, was_new = _ensure_channel(
            s, f"{name} Channel", name, top.get("why", "")[:400],
            persona, top.get("visual_approach", visual), default=True)
        if was_new:
            created.append(name)
        for alt in niche_alternatives():
            an = alt.get("name", "")
            if not an:
                continue
            p, v = _persona_for(an)
            _, new = _ensure_channel(s, f"{an} Channel", an, alt.get("why", "")[:400], p, v)
            if new:
                created.append(an)
        channels = s.exec(select(Channel)).all()
        ids = [(cc.id, cc.niche) for cc in channels]

    print(f"Portfolio now has {len(ids)} channels:")
    for cid, niche in ids:
        print(f"  [{cid}] {niche}")
    if created:
        print("Created:", ", ".join(created))

    if with_topics:
        from app.pipeline import research
        for cid, niche in ids:
            try:
                tids = research.generate_topics(cid, n=6)
                print(f"  + {len(tids)} topic ideas for [{cid}] {niche}")
            except Exception as e:  # noqa: BLE001
                print(f"  ! topic generation failed for {niche}: {e}")


if __name__ == "__main__":
    main(with_topics="--topics" in sys.argv)
