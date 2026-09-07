"""Apply config/seo_paranormal.json to the paranormal channel, make it the MAIN
channel, and seed distinct evergreen tags for the other channels so tags are
genuinely different per channel.

    python scripts/apply_seo.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select  # noqa: E402

from app.config import CONFIG_DIR  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, ChannelStatus  # noqa: E402

_GENERIC = ["explained", "documentary", "facts", "mystery", "educational", "story"]
_STOP = {"and", "the", "for", "with", "that", "into", "only", "etc", "channel", "cases",
         "narrated", "framed", "never", "reframed", "rendered", "speculation", "deep"}


def _seed_tags(ch: Channel) -> list[str]:
    text = f"{ch.niche or ''} {ch.name or ''}".lower()
    words = [w for w in re.findall(r"[a-z][a-z\-']{3,}", text) if w not in _STOP]
    out: list[str] = []
    for w in words + _GENERIC:
        if w not in out:
            out.append(w)
    return out[:14]


def main() -> None:
    init_db()
    seo = json.loads((CONFIG_DIR / "seo_paranormal.json").read_text("utf-8"))
    cn = seo["channel_name"]

    with session_scope() as s:
        # paranormal channel by niche
        para = s.exec(select(Channel).where(Channel.niche == "Paranormal & Unexplained")).first()
        if not para:
            print("Paranormal channel not found"); return

        # clear existing default flags
        for c in s.exec(select(Channel)).all():
            if c.is_default:
                c.is_default = False
                s.add(c)

        para.name = cn["best"]
        para.description = seo.get("channel_about", "")
        st = dict(para.settings or {})
        st.update({
            "channel_name": cn["best"],
            "channel_handle": cn["handle"],
            "tagline": cn.get("tagline", ""),
            "description_template": seo["description_template"],
            "tags": seo["evergreen_tags"],
            "hashtags": seo["hashtags"],
            "channel_keywords": seo["channel_keywords"],
            "title_patterns": seo.get("title_patterns", []),
        })
        para.settings = st
        para.is_default = True
        para.status = ChannelStatus.ACTIVE
        s.add(para)
        print(f"MAIN channel set → [{para.id}] {para.name} ({cn['handle']})")
        print(f"  evergreen tags: {len(seo['evergreen_tags'])} | hashtags: {seo['hashtags']}")

        # seed distinct tags for the other channels (so tags differ per channel)
        seeded = 0
        for ch in s.exec(select(Channel)).all():
            if ch.id == para.id:
                continue
            cst = dict(ch.settings or {})
            if not cst.get("tags"):
                cst["tags"] = _seed_tags(ch)
                cst.setdefault("hashtags", ["#" + (ch.name or "video").split()[0].lower()])
                ch.settings = cst
                s.add(ch)
                seeded += 1
        print(f"  seeded distinct tags for {seeded} other channel(s)")


if __name__ == "__main__":
    main()
