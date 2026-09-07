"""Stock VIDEO b-roll providers (Pexels / Pixabay) — real moving footage matched
to a scene, downloaded ready for the renderer. Free with an API key.

This makes videos genuinely MOVE (real motion clips) instead of only panning over
stills. `search_clip()` returns a local .mp4 path or None (never raises).
"""
from __future__ import annotations

import logging
from pathlib import Path

import httpx

from ..config import settings

log = logging.getLogger("video")
_UA = "YT-Automation-Studio/1.0"


def _download(url: str, out_path: str) -> str:
    with httpx.Client(timeout=120, follow_redirects=True, headers={"User-Agent": _UA}) as c:
        r = c.get(url)
        r.raise_for_status()
        data = r.content
    if len(data) < 20000:
        raise RuntimeError("clip too small")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(data)
    return out_path


def pexels_clip(query: str, out_path: str, *, width: int = 1920, height: int = 1080,
                seed: int = 0) -> str | None:
    key = settings.key("pexels")
    if not key:
        return None
    portrait = height > width
    orientation = "portrait" if portrait else "landscape"
    try:
        with httpx.Client(timeout=30, headers={"Authorization": key, "User-Agent": _UA}) as c:
            r = c.get("https://api.pexels.com/videos/search",
                      params={"query": query, "per_page": 12, "orientation": orientation})
            r.raise_for_status()
            vids = r.json().get("videos", []) or []
    except Exception as e:  # noqa: BLE001
        log.debug("pexels video search failed: %s", e)
        return None
    if not vids:
        return None
    order = list(range(len(vids)))
    start = abs(int(seed)) % len(vids)
    order = order[start:] + order[:start]
    want_h = 1920 if portrait else 1080
    for idx in order:
        files = vids[idx].get("video_files", []) or []

        def _ok(f):
            w, h = (f.get("width") or 0), (f.get("height") or 0)
            if portrait and h <= w:
                return False
            if not portrait and w <= h:
                return False
            return h >= 540
        cand = sorted((f for f in files if _ok(f)),
                      key=lambda f: abs((f.get("height") or 0) - want_h))
        for f in cand[:3]:
            try:
                return _download(f["link"], out_path)
            except Exception:
                continue
    return None


def pixabay_clip(query: str, out_path: str, *, width: int = 1920, height: int = 1080,
                 seed: int = 0) -> str | None:
    key = settings.key("pixabay")
    if not key:
        return None
    try:
        with httpx.Client(timeout=30, headers={"User-Agent": _UA}) as c:
            r = c.get("https://pixabay.com/api/videos/",
                      params={"key": key, "q": query, "per_page": 12, "safesearch": "true"})
            r.raise_for_status()
            hits = r.json().get("hits", []) or []
    except Exception as e:  # noqa: BLE001
        log.debug("pixabay video search failed: %s", e)
        return None
    if not hits:
        return None
    order = list(range(len(hits)))
    start = abs(int(seed)) % len(hits)
    order = order[start:] + order[:start]
    for idx in order:
        vfiles = hits[idx].get("videos", {}) or {}
        for q in ("large", "medium", "small"):
            f = vfiles.get(q) or {}
            if f.get("url"):
                try:
                    return _download(f["url"], out_path)
                except Exception:
                    continue
    return None


def search_clip(query: str, out_path: str, **kw) -> str | None:
    """Real stock video clip for `query` (Pexels first, then Pixabay). None if none."""
    return pexels_clip(query, out_path, **kw) or pixabay_clip(query, out_path, **kw)


def available() -> bool:
    return bool(settings.key("pexels") or settings.key("pixabay"))
