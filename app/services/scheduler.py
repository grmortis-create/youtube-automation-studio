"""Optional APScheduler-driven automation: scheduled analytics pulls, learning
passes, weekly portfolio reviews, and cadence-based autopilot for active/scaling
channels. Only started when settings['scheduler_enabled'] is true.
"""
from __future__ import annotations

import logging
import math

from ..config import settings

log = logging.getLogger("scheduler")


def _submit(job_type: str, **kw):
    from ..jobs import manager
    try:
        return manager.submit(job_type, **kw)
    except Exception as e:  # noqa: BLE001
        log.warning("scheduler submit %s failed: %s", job_type, e)
        return None


def _all_channels():
    from sqlmodel import select
    from ..db import session_scope
    from ..models import Channel
    with session_scope() as s:
        return [(c.id, c.status, c.cadence_per_week, c.niche) for c in s.exec(select(Channel)).all()]


def _daily_analytics():
    from ..models import JobType
    for cid, *_ in _all_channels():
        _submit(JobType.ANALYTICS, title="Scheduled analytics", channel_id=cid, params={"channel_id": cid})


def _daily_learn():
    from ..models import JobType
    _submit(JobType.LEARN, title="Scheduled learning pass", params={"channel_id": None})


def _weekly_portfolio():
    from ..models import JobType
    _submit(JobType.PORTFOLIO, title="Weekly portfolio review")


def _cadence_autopilot():
    """Submit enough pipeline jobs per day to meet each active channel's weekly cadence."""
    from ..config import settings as _s
    from ..models import ChannelStatus, JobType, Video, VideoStatus
    from ..db import session_scope
    publish = bool(_s.get("autopilot_publish", False))
    for cid, status, cadence, niche in _all_channels():
        if status not in (ChannelStatus.ACTIVE, ChannelStatus.SCALING):
            continue
        per_day = max(1, math.ceil((cadence or 3) / 7))
        for _ in range(per_day):
            with session_scope() as sess:
                v = Video(channel_id=cid, fmt="long", status=VideoStatus.IDEA,
                          privacy=_s.get("default_privacy", "private"),
                          meta={"auto_topic": True, "publish": publish})
                sess.add(v); sess.flush(); sess.refresh(v)
                vid = v.id
            _submit(JobType.PIPELINE, title=f"Autopilot: {niche}", channel_id=cid, video_id=vid,
                    params={"publish": publish, "auto_topic": True})


def _publish_due():
    """Upload APPROVED videos that are due (scheduled_at in the past, or unscheduled).
    Self-gated: only runs when 'auto_publish_approved' is on AND YouTube is connected,
    so toggling the setting at runtime takes effect without a restart."""
    if not settings.get("auto_publish_approved", False):
        return
    try:
        from ..services import youtube
        if not youtube.auth_status().get("authorized"):
            return
    except Exception:
        return
    from datetime import datetime
    from sqlmodel import select
    from ..db import session_scope
    from ..models import JobType, Video, VideoStatus
    now = datetime.utcnow()
    due = []
    with session_scope() as s:
        rows = s.exec(select(Video).where(Video.approved == True)).all()  # noqa: E712
        for v in rows:
            if v.youtube_video_id or v.status not in (VideoStatus.READY, VideoStatus.ASSEMBLED, VideoStatus.SCHEDULED):
                continue
            if v.scheduled_at and v.scheduled_at > now:
                continue
            due.append((v.id, v.privacy))
    for vid, privacy in due:
        log.info("auto-publishing approved video %s", vid)
        _submit(JobType.UPLOAD, title=f"Scheduled upload: video {vid}", video_id=vid,
                params={"privacy": privacy or "public", "publish_short": True})


def _publish_social_due():
    """Publish scheduled multi-platform social posts whose time has come. Self-gated
    by 'social_autopublish' so toggling at runtime works without a restart."""
    if not settings.get("social_autopublish", False):
        return
    from ..models import JobType
    try:
        from ..services import social_publish
        due = social_publish.due_posts()
        if due:
            _submit(JobType.PUBLISH, title=f"Auto-publish {len(due)} due post(s)",
                    params={"action": "due"})
    except Exception as e:  # noqa: BLE001
        log.warning("social publish check failed: %s", e)


def _sync_social_metrics():
    from ..models import JobType
    _submit(JobType.SOCIAL_METRICS, title="Scheduled social metrics sync", params={})


# ── Clip Hunter schedules ────────────────────────────────────────────────────
SCHEDULER = None          # the running AsyncIOScheduler (set by build_scheduler)
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _run_hunt(hunt_id: int):
    from ..db import session_scope
    from ..models import Hunt, JobType
    with session_scope() as s:
        h = s.get(Hunt, hunt_id)
        if not h or not h.enabled or h.status == "running":
            return
        title = f"Hunt: {h.name or h.theme}"
        channel_id = h.channel_id
    _submit(JobType.HUNT, title=title, channel_id=channel_id, params={"hunt_id": hunt_id})


def hunt_times(schedule: dict) -> list[tuple[int, int]]:
    """{"times": ["09:00", "18:30"]} or {"hour": 9, "minute": 0} → [(9, 0), …]."""
    out: list[tuple[int, int]] = []
    for t in (schedule or {}).get("times") or []:
        m = __import__("re").match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*$", str(t))
        if m and int(m.group(1)) < 24:
            out.append((int(m.group(1)), int(m.group(2) or 0)))
    if not out and (schedule or {}).get("hour") is not None:
        out.append((int(schedule["hour"]) % 24, int(schedule.get("minute") or 0) % 60))
    return sorted(set(out))


def sync_hunts(sch=None) -> int:
    """(Re)register one cron job per enabled hunt time, in the PC's local time.
    Called at start-up and after every hunt change."""
    sch = sch or SCHEDULER
    if sch is None:
        return 0
    from apscheduler.triggers.cron import CronTrigger
    from sqlmodel import select
    from ..db import session_scope
    from ..models import Hunt
    try:
        from tzlocal import get_localzone
        tz = get_localzone()
    except Exception:  # noqa: BLE001
        tz = None
    wanted: dict[str, tuple] = {}
    master = bool(settings.get("hunt_enabled", True))
    with session_scope() as s:
        for h in s.exec(select(Hunt)).all():
            if not h.enabled or not master:
                continue
            days = [d for d in ((h.schedule or {}).get("days") or []) if d in _DAYS]
            dow = ",".join(days) if days and len(days) < 7 else "*"
            for hh, mm in hunt_times(h.schedule or {}):
                wanted[f"hunt_{h.id}_{hh:02d}{mm:02d}"] = (h.id, hh, mm, dow)
    for job in list(sch.get_jobs()):
        if job.id.startswith("hunt_") and job.id not in wanted:
            sch.remove_job(job.id)
    for jid, (hid, hh, mm, dow) in wanted.items():
        sch.add_job(_run_hunt, CronTrigger(hour=hh, minute=mm, day_of_week=dow, timezone=tz),
                    args=[hid], id=jid, replace_existing=True, misfire_grace_time=1800, coalesce=True)
    return len(wanted)


def next_hunt_runs() -> dict[int, str]:
    """hunt id → next run (ISO, UTC) for the UI."""
    out: dict[int, str] = {}
    if SCHEDULER is None:
        return out
    for job in SCHEDULER.get_jobs():
        if job.id.startswith("hunt_") and job.next_run_time:
            hid = int(job.id.split("_")[1])
            iso = job.next_run_time.astimezone(__import__("datetime").timezone.utc).isoformat()
            if hid not in out or iso < out[hid]:
                out[hid] = iso
    return out


def sync_features(sch=None) -> None:
    """Add or remove the optional scheduled jobs so they follow the feature
    switches at runtime (no restart): analytics + learning, the weekly
    portfolio review, cadence autopilot and the hunt schedules."""
    sch = sch or SCHEDULER
    if sch is None:
        return
    from apscheduler.triggers.cron import CronTrigger
    settings.reload()
    wanted = {
        "daily_analytics": (bool(settings.get("auto_analytics", True)), _daily_analytics,
                            dict(hour=int(settings.get("analytics_hour", 2)))),
        "daily_learn": (bool(settings.get("auto_analytics", True)), _daily_learn,
                        dict(hour=int(settings.get("learn_hour", 3)))),
        "weekly_portfolio": (bool(settings.get("auto_portfolio", True)), _weekly_portfolio,
                             dict(day_of_week="mon", hour=4)),
        "cadence_autopilot": (bool(settings.get("autopilot_enabled", False)), _cadence_autopilot,
                              dict(hour=int(settings.get("autopilot_hour", 6)))),
    }
    for jid, (on, fn, cron) in wanted.items():
        exists = sch.get_job(jid) is not None
        if on:
            sch.add_job(fn, CronTrigger(**cron), id=jid, replace_existing=True)
        elif exists:
            sch.remove_job(jid)
    sync_hunts(sch)


def build_scheduler():
    """Return a configured (not-yet-started) AsyncIOScheduler."""
    global SCHEDULER
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    sch = AsyncIOScheduler(timezone="UTC")
    SCHEDULER = sch
    # Always present + self-gated: publishes approved/scheduled videos when due.
    sch.add_job(_publish_due, IntervalTrigger(minutes=int(settings.get("publish_check_minutes", 10))),
                id="publish_due", replace_existing=True)
    # Social: publish due multi-platform posts + daily cross-platform metrics sync.
    sch.add_job(_publish_social_due, IntervalTrigger(minutes=int(settings.get("social_publish_check_minutes", 5))),
                id="publish_social_due", replace_existing=True)
    sch.add_job(_sync_social_metrics, CronTrigger(hour=int(settings.get("social_metrics_hour", 5))),
                id="sync_social_metrics", replace_existing=True)
    sync_features(sch)
    try:
        n = sync_hunts(sch)
        if n:
            log.info("clip hunter: %d scheduled run(s)", n)
    except Exception as e:  # noqa: BLE001
        log.warning("hunt schedules not loaded: %s", e)
    log.info("scheduler configured with %d job(s)", len(sch.get_jobs()))
    return sch
