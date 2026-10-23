"""Feature switches — one list of everything the studio can do on its own,
each with an on/off switch that takes effect at once (no restart).

Page features also hide their page from the menu, so the studio only shows
what you use. Scheduled features add or remove their jobs in the running
scheduler; the live switch starts or stops the stream watchers.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..config import settings

router = APIRouter(prefix="/api")

# key, label, what it does, (on value, off value), default
GROUPS: list[tuple[str, str, list[tuple]]] = [
    ("pages", "Pages in the menu", [
        ("feature_create", "Create", "Write and build AI videos from a topic (script, voice, pictures, thumbnail).", (True, False), True),
        ("feature_clips", "Clips", "Paste a link and get its best moments as finished vertical shorts.", (True, False), True),
        ("feature_hunt", "Hunt", "Themes the studio researches on a schedule to find viral clips.", (True, False), True),
        ("feature_live", "Live", "Watch Twitch / Kick / YouTube streams and clip the big moments.", (True, False), True),
    ]),
    ("clips", "Clips", [
        ("clip_engine", "Smart clip engine", "AI picks complete moments, follows faces into 9:16 and uses the pro caption styles. Off = the simple classic cutter.", ("smart", "classic"), "smart"),
        ("clip_captions", "Captions", "Word-by-word captions on every clip.", (True, False), True),
        ("clip_title_card", "Title card", "A hook title at the top of each clip.", (True, False), True),
        ("clip_pacing", "Cut dead air", "Remove pauses and filler words (\"um\", \"uh\") from clips.", ("tight", "natural"), "tight"),
        ("whisper_device", "GPU speech-to-text", "Transcribe on the graphics card (much faster). Off = CPU only.", ("auto", "cpu"), "auto"),
    ]),
    ("hunt", "Hunt and remix", [
        ("hunt_enabled", "Run hunt schedules", "Hunts run on their own at the times you set. Off = only when you press Run.", (True, False), True),
        ("remix_voiceover", "AI voice-over on remixes", "A spoken hook or story over each remixed clip.", (True, False), True),
        ("remix_credit", "Credit the creator", "\"VIA @CREATOR\" on screen and a credit line in every caption.", (True, False), True),
    ]),
    ("live", "Live clipper", [
        ("live_enabled", "Watch live channels", "Buffer the streams on your watch list and read their chat.", (True, False), True),
        ("live_auto_render", "Render moments at once", "Make the vertical clip as soon as a moment is cut.", (True, False), True),
    ]),
    ("publish", "Publishing", [
        ("social_autopublish", "Auto-post scheduled posts", "Scheduled TikTok / Reels / Shorts posts go out on their own at their time.", (True, False), False),
        ("auto_publish_approved", "Auto-upload approved videos", "Videos you approve upload to YouTube by themselves at their slot.", (True, False), False),
        ("ab_enabled", "A/B test hooks", "Allow posting two hook variants and keeping the winner.", (True, False), True),
    ]),
    ("auto", "Automation and learning", [
        ("autopilot_enabled", "Autopilot", "Every day, make new videos for channels marked active or scaling.", (True, False), False),
        ("auto_analytics", "Daily analytics + learning", "Pull YouTube stats every night and turn them into lessons for the next scripts.", (True, False), True),
        ("auto_portfolio", "Weekly channel review", "Every Monday, score each channel: keep, scale, pivot or kill.", (True, False), True),
        ("h3_enabled", "Local video model (MiniMax H3)", "Animate scenes on this PC's GPU. Slow: minutes per clip.", (True, False), False),
    ]),
]

_INDEX = {item[0]: item for _, _, items in GROUPS for item in items}
PAGE_KEYS = {"feature_create": "create", "feature_clips": "clips", "feature_hunt": "hunt", "feature_live": "live"}


def _is_on(item: tuple) -> bool:
    key, _label, _desc, (on_val, _off_val), default = item
    val = settings.get(key, default)
    return val == on_val if not isinstance(on_val, bool) else bool(val)


def state() -> dict:
    groups = []
    for gid, name, items in GROUPS:
        groups.append({"id": gid, "name": name,
                       "items": [{"key": it[0], "label": it[1], "description": it[2], "on": _is_on(it)}
                                 for it in items]})
    pages = {route: _is_on(_INDEX[key]) for key, route in PAGE_KEYS.items()}
    return {"groups": groups, "pages": pages}


@router.get("/features")
def get_features():
    settings.reload()
    return state()


@router.post("/features")
def set_feature(payload: dict):
    key = str(payload.get("key") or "")
    item = _INDEX.get(key)
    if not item:
        raise HTTPException(404, f"unknown feature: {key}")
    on_val, off_val = item[3]
    settings.save_file({key: on_val if payload.get("on") else off_val})
    settings.reload()
    _apply(key)
    return state()


def _apply(key: str) -> None:
    """Make the change real now: scheduler jobs, live watchers, model probes."""
    try:
        from ..services.scheduler import sync_features
        sync_features()
    except Exception:  # noqa: BLE001
        pass
    if key == "live_enabled":
        try:
            from ..services.live import manager
            manager.apply()
        except Exception:  # noqa: BLE001
            pass
    if key == "whisper_device":
        try:
            from ..services import transcribe
            transcribe._MODEL, transcribe._MODEL_KEY = None, None   # reload on the next use
        except Exception:  # noqa: BLE001
            pass
