"""Platform-adapter registry — one uniform surface over every social platform.

The rest of the studio talks to social platforms only through this package:

    from app.services.platforms import get_adapter, available_platforms, status_all

    adapter = get_adapter(post.platform)
    result  = adapter.publish(post, media_path)     # never raises
    metrics = adapter.fetch_metrics(post)           # {} on failure

Adapters are cheap, stateless objects (they read tokens fresh from ``settings``
on every call) so we instantiate one singleton per platform lazily and cache it.

Supported platforms: youtube, tiktok, instagram, facebook. ``get_adapter`` is
tolerant of aliases ("yt", "ig", "fb", "reels", "meta"→facebook) and unknown
platforms fall back to a generic :class:`~.base.PlatformAdapter` whose
``publish`` always :func:`~.base.manual_export`-bundles — so the app degrades
gracefully rather than crashing on a typo'd platform slug.
"""
from __future__ import annotations

import logging
from typing import Any

from .base import PlatformAdapter, manual_export  # noqa: F401 (re-exported)
from .facebook import FacebookAdapter
from .instagram import InstagramAdapter
from .tiktok import TikTokAdapter
from .youtube import YouTubeAdapter

log = logging.getLogger("platforms")

__all__ = [
    "PlatformAdapter", "manual_export",
    "YouTubeAdapter", "TikTokAdapter", "InstagramAdapter", "FacebookAdapter",
    "get_adapter", "available_platforms", "status_all",
]

# Canonical platform slug -> adapter class.
_ADAPTERS: dict[str, type[PlatformAdapter]] = {
    "youtube": YouTubeAdapter,
    "tiktok": TikTokAdapter,
    "instagram": InstagramAdapter,
    "facebook": FacebookAdapter,
}

# Friendly aliases so callers can pass loose slugs.
_ALIASES: dict[str, str] = {
    "yt": "youtube",
    "shorts": "youtube",
    "tt": "tiktok",
    "tik_tok": "tiktok",
    "ig": "instagram",
    "insta": "instagram",
    "reels": "instagram",
    "fb": "facebook",
    "meta": "facebook",
}

# Lazily-instantiated singleton adapters (keyed by canonical slug).
_INSTANCES: dict[str, PlatformAdapter] = {}


def _canonical(platform: str) -> str:
    """Normalise a possibly-aliased platform slug to a canonical one."""
    p = (platform or "").strip().lower()
    return _ALIASES.get(p, p)


def get_adapter(platform: str) -> PlatformAdapter:
    """Return the (cached) adapter for ``platform``.

    Unknown platforms return a generic :class:`PlatformAdapter` (whose
    ``publish`` manual-exports and whose ``fetch_metrics`` returns ``{}``), so
    this never raises for a bad slug.
    """
    slug = _canonical(platform)
    if slug in _INSTANCES:
        return _INSTANCES[slug]

    cls = _ADAPTERS.get(slug)
    if cls is None:
        log.warning("no adapter for platform %r — using manual-export fallback", platform)
        inst: PlatformAdapter = PlatformAdapter()
        inst.platform = slug or (platform or "unknown")
    else:
        inst = cls()
    _INSTANCES[slug] = inst
    return inst


def available_platforms() -> list[str]:
    """Return the canonical slugs of all registered platform adapters."""
    return list(_ADAPTERS.keys())


def status_all() -> dict[str, dict[str, Any]]:
    """Return ``{platform: auth_status()}`` for every registered platform.

    Each ``auth_status`` is individually guarded so one misbehaving adapter
    can't break the whole status sweep.
    """
    out: dict[str, dict[str, Any]] = {}
    for slug in _ADAPTERS:
        try:
            out[slug] = get_adapter(slug).auth_status()
        except Exception as e:  # noqa: BLE001 — auth_status shouldn't raise, but be safe
            out[slug] = {"connected": False, "mode": "manual",
                         "reason": f"status error: {e}", "handle": ""}
    return out
