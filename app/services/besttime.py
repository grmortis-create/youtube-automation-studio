"""Multi-platform best-time-to-post engine.

Per-platform optimal weekly windows — researched from the largest 2026 datasets
(Buffer 52M+ posts, Sprout Social ~2B engagements, Hootsuite, Later) — live in
``config/best_times.json``. This module turns those windows into concrete upcoming
datetime slots for each platform, so the scheduler and the Publish/Calendar UI can
release the same clip into each platform's own peak window.

All windows are expressed in LOCAL AUDIENCE TIME (``settings['local_tz']``, default
US Eastern); returned slots carry both a human ``local`` string and a UTC ``iso``.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..config import CONFIG_DIR, settings

_DAYMAP = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}

# Compact fallback (mirrors config/best_times.json) so scheduling still works if the
# file is missing/corrupt.
_DEFAULT: dict = {
    "meta": {"timezone": "America/New_York"},
    "platforms": {
        "youtube": [
            {"day": "Fri", "start_hour": 16, "end_hour": 19, "score": 95},
            {"day": "Sat", "start_hour": 15, "end_hour": 18, "score": 90},
            {"day": "Thu", "start_hour": 18, "end_hour": 21, "score": 88},
            {"day": "Sun", "start_hour": 15, "end_hour": 17, "score": 85},
        ],
        "tiktok": [
            {"day": "Sun", "start_hour": 9, "end_hour": 11, "score": 92},
            {"day": "Wed", "start_hour": 13, "end_hour": 18, "score": 90},
            {"day": "Tue", "start_hour": 14, "end_hour": 18, "score": 88},
            {"day": "Thu", "start_hour": 14, "end_hour": 18, "score": 85},
        ],
        "instagram": [
            {"day": "Wed", "start_hour": 12, "end_hour": 15, "score": 93},
            {"day": "Tue", "start_hour": 13, "end_hour": 19, "score": 90},
            {"day": "Thu", "start_hour": 9, "end_hour": 14, "score": 88},
        ],
        "facebook": [
            {"day": "Thu", "start_hour": 9, "end_hour": 14, "score": 92},
            {"day": "Wed", "start_hour": 12, "end_hour": 16, "score": 90},
            {"day": "Tue", "start_hour": 12, "end_hour": 16, "score": 86},
        ],
    },
}

PLATFORMS = ("youtube", "tiktok", "instagram", "facebook")


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def _local_tz():
    return _tz(str(settings.get("local_tz", "America/New_York")))


def load_windows() -> dict:
    f = CONFIG_DIR / str(settings.get("best_times_file", "best_times.json"))
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            pass
    return dict(_DEFAULT)


def platform_windows(platform: str) -> list[dict]:
    data = load_windows()
    plats = data.get("platforms", data)
    return list(plats.get(platform, []))


def upcoming(platform: str, *, days: int = 14, after: datetime | None = None) -> list[dict]:
    """All optimal slots for a platform over the next ``days``, chronologically.
    Each slot fires at its window's start hour on the matching weekday."""
    z = _local_tz()
    now = (after.astimezone(z) if after else datetime.now(z))
    out: list[dict] = []
    for w in platform_windows(platform):
        for d in range(days + 1):
            day = now + timedelta(days=d)
            if _DAYMAP[day.weekday()] != w.get("day"):
                continue
            slot = day.replace(hour=int(w.get("start_hour", 12)), minute=0,
                               second=0, microsecond=0)
            if slot <= now:
                continue
            out.append({
                "platform": platform,
                "iso": slot.astimezone(timezone.utc).isoformat(),
                "local": slot.strftime("%a %b %d · %-I:%M %p") if _supports_dash()
                         else slot.strftime("%a %b %d · %I:%M %p").replace(" 0", " "),
                "score": float(w.get("score", 70)),
                "window": f"{int(w.get('start_hour', 12)):02d}:00-{int(w.get('end_hour', 13)):02d}:00",
            })
    out.sort(key=lambda s: s["iso"])
    return out


def _supports_dash() -> bool:
    try:
        datetime.now().strftime("%-I")
        return True
    except Exception:
        return False


def best_slot(platform: str, *, after: datetime | None = None) -> dict | None:
    """The single best upcoming slot: highest-scoring window inside the next ~4 days,
    breaking ties by soonest."""
    up = upcoming(platform, after=after)
    if not up:
        return None
    horizon = up[:10] or up
    return sorted(horizon, key=lambda s: (-s["score"], s["iso"]))[0]


def next_slot_iso(platform: str, *, after: datetime | None = None) -> str:
    s = best_slot(platform, after=after)
    return s["iso"] if s else datetime.now(timezone.utc).isoformat()


def stagger_slots(platform: str, count: int, *, gap_hours: int = 24,
                  after: datetime | None = None) -> list[str]:
    """`count` best slots for A/B or a drip, each at least `gap_hours` after the last."""
    z = _local_tz()
    picks: list[str] = []
    cursor = after or datetime.now(z)
    for _ in range(max(1, count)):
        s = best_slot(platform, after=cursor)
        if not s:
            break
        picks.append(s["iso"])
        cursor = datetime.fromisoformat(s["iso"]) + timedelta(hours=gap_hours)
    return picks


def summary() -> dict:
    """Full picture for the UI: every platform's next few slots + the raw windows."""
    data = load_windows()
    return {
        "meta": data.get("meta", {}),
        "timezone": str(settings.get("local_tz", "America/New_York")),
        "windows": data.get("platforms", {}),
        "next": {p: upcoming(p)[:6] for p in PLATFORMS},
    }
