"""Upload scheduling strategy + next-best-slot suggestions.

The optimal publish window (researched, US + EU-overlap, high-CPM audience) lives
in config/schedule_strategy.json; this module turns it into concrete upcoming
datetime slots the calendar/approve UI and the scheduler can use.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..config import CONFIG_DIR

_DAYMAP = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}

_DEFAULT = {
    "timezone": "America/New_York",
    "best_days": ["Thu", "Fri", "Sat", "Sun"],
    "best_hours": [14, 15, 16],
    "why": ("Publishing ~2-4pm US Eastern lets a video mature before the 6-10pm ET US prime-time "
            "surge while landing in the 7-10pm evening window across the UK/EU — capturing the "
            "highest-CPM audiences (US, UK, CA, AU, DE) in one slot. Thu-Sun see the strongest "
            "watch-time and weekend binge behaviour."),
}


def get_strategy() -> dict:
    f = CONFIG_DIR / "schedule_strategy.json"
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            pass
    return dict(_DEFAULT)


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


def suggest_slots(count: int = 6) -> dict:
    strat = get_strategy()
    tz = _tz(strat.get("timezone", "America/New_York"))
    days = set(strat.get("best_days", _DEFAULT["best_days"]))
    hours = list(strat.get("best_hours", _DEFAULT["best_hours"]))
    now = datetime.now(tz)
    probe = now.replace(minute=0, second=0, microsecond=0)
    slots = []
    safety = 0
    while len(slots) < count and safety < 24 * 60:
        safety += 1
        probe = probe + timedelta(hours=1)
        if _DAYMAP[probe.weekday()] in days and probe.hour in hours and probe > now:
            slots.append(probe)
    return {
        "timezone": strat.get("timezone"),
        "why": strat.get("why", ""),
        "best_days": strat.get("best_days"),
        "best_hours": strat.get("best_hours"),
        "slots": [{"local": s.strftime("%a %b %d, %Y · %I:%M %p %Z"),
                   "iso": s.astimezone(timezone.utc).isoformat()} for s in slots],
    }


def next_slot_iso() -> str:
    s = suggest_slots(1)["slots"]
    return s[0]["iso"] if s else datetime.now(timezone.utc).isoformat()
