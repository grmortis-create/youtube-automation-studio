"""Royalty-free background-music library (Kevin MacLeod / incompetech.com, CC-BY 4.0).

Curated by mood; downloaded into data/music/channel_<id>/ so the renderer auto-mixes
a bed under the narration. CC-BY requires crediting the artist — `attribution_text()`
produces the line that gets appended to each video's description.
"""
from __future__ import annotations

import logging
import urllib.parse
from pathlib import Path

import httpx

from ..config import MUSIC_DIR

log = logging.getLogger("music")

_BASE = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"

# mood -> candidate Kevin MacLeod track titles (graceful: missing ones are skipped)
LIBRARY: dict[str, list[str]] = {
    "dark": ["Darkest Child", "Anguish", "Echoes of Time", "Long Note Two", "Long Note Three",
             "Ossuary 6 - Air", "Crypto", "Dark Times", "Unseen Horrors", "Hush"],
    "mystery": ["Mysterioso", "The Descent", "Floating Cities", "Spy Glass", "Investigations",
                "Long Note Four", "Phantom from Space", "Anxiety"],
    "epic": ["Heroic Age", "Strength of the Titans", "Clash Defiant", "Ossuary 5 - Rest",
             "Rynos Theme", "Prelude and Action", "The Pyre"],
    "calm": ["Healing", "Reflections", "Tranquility", "Sincerely", "Peaceful Mind",
             "Sovereign", "Lightless Dawn"],
    "tense": ["Anguish", "Dark Walk", "Disquiet", "Unseen Horrors", "Static Motion"],
    # cheerful, wholesome beds for the kids-songs / animation channel (free fallback)
    "kids": ["Carefree", "Monkeys Spinning Monkeys", "The Show Must Be Go", "Sneaky Snitch",
             "Fluffing a Duck", "Pixelland", "Itty Bitty 8 Bit", "Happy Alley", "Cipher", "Wallpaper"],
    "happy": ["Carefree", "Happy Alley", "Pixelland", "Cipher", "Wallpaper", "Sunday Plans", "Cute"],
    # neutral, modern instrumental beds for AI/tech NEWS roundups (subtle, ducked)
    "news": ["The Builder", "Inspired", "Deliberate Thought", "Sidewalk Shade", "Wholesome", "Bossa Antigua"],
    "tech": ["The Builder", "Inspired", "Deliberate Thought", "Faster Does It", "Hot Pursuit", "Spy Glass"],
}

DEFAULT_MOOD = "dark"


def _url(title: str) -> str:
    return _BASE + urllib.parse.quote(title) + ".mp3"


def channel_music_dir(channel_id: int) -> Path:
    d = MUSIC_DIR / f"channel_{channel_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def download_mood(mood: str, dest_dir: Path | str, count: int = 4) -> list[str]:
    """Download up to `count` tracks of a mood into dest_dir. Returns track titles saved."""
    titles = LIBRARY.get(mood) or LIBRARY[DEFAULT_MOOD]
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for title in titles:
        if len(saved) >= count:
            break
        fp = dest / (title.replace(" ", "_").replace("-", "") + ".mp3")
        if fp.exists() and fp.stat().st_size > 50000:
            saved.append(title)
            continue
        try:
            with httpx.Client(timeout=120, follow_redirects=True,
                              headers={"User-Agent": "YT-Automation-Studio/1.0"}) as c:
                r = c.get(_url(title))
                r.raise_for_status()
            if len(r.content) > 50000:
                fp.write_bytes(r.content)
                saved.append(title)
        except Exception as e:  # noqa: BLE001
            log.debug("music download '%s' failed: %s", title, e)
    return saved


def attribution_text(titles: list[str]) -> str:
    if not titles:
        return ""
    joined = ", ".join(f'"{t}"' for t in titles)
    return (f"🎵 Music: {joined} by Kevin MacLeod (incompetech.com) — "
            "licensed under Creative Commons: By Attribution 4.0 "
            "(creativecommons.org/licenses/by/4.0/).")
