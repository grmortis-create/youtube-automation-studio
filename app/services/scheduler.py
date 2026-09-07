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


def build_scheduler():
    """Return a configured (not-yet-started) AsyncIOScheduler."""
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    sch = AsyncIOScheduler(timezone="UTC")
    # Always present + self-gated: publishes approved/scheduled videos when due.
    sch.add_job(_publish_due, IntervalTrigger(minutes=int(settings.get("publish_check_minutes", 10))),
                id="publish_due", replace_existing=True)
    # Social: publish due multi-platform posts + daily cross-platform metrics sync.
    sch.add_job(_publish_social_due, IntervalTrigger(minutes=int(settings.get("social_publish_check_minutes", 5))),
                id="publish_social_due", replace_existing=True)
    sch.add_job(_sync_social_metrics, CronTrigger(hour=int(settings.get("social_metrics_hour", 5))),
                id="sync_social_metrics", replace_existing=True)
    if settings.get("auto_analytics", True):
        sch.add_job(_daily_analytics, CronTrigger(hour=int(settings.get("analytics_hour", 2))),
                    id="daily_analytics", replace_existing=True)
        sch.add_job(_daily_learn, CronTrigger(hour=int(settings.get("learn_hour", 3))),
                    id="daily_learn", replace_existing=True)
    if settings.get("auto_portfolio", True):
        sch.add_job(_weekly_portfolio, CronTrigger(day_of_week="mon", hour=4),
                    id="weekly_portfolio", replace_existing=True)
    if settings.get("autopilot_enabled", False):
        sch.add_job(_cadence_autopilot, CronTrigger(hour=int(settings.get("autopilot_hour", 6))),
                    id="cadence_autopilot", replace_existing=True)
    log.info("scheduler configured with %d job(s)", len(sch.get_jobs()))
    return sch
