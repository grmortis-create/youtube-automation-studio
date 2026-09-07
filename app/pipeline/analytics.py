"""Analytics pull — refresh per-video and per-channel stats from YouTube.

``run_analytics`` is the JobType.ANALYTICS handler. For every PUBLISHED video
that carries a ``youtube_video_id`` (optionally filtered to one channel) it:

  * fetches Data-API + Analytics-API metrics via ``services.youtube``,
  * inserts an :class:`AnalyticsSnapshot` row, and
  * computes one :class:`ChannelAnalyticsSnapshot` per touched channel.

It degrades gracefully: if YouTube isn't connected it emits a clear warning and
returns ``{"skipped": "not authorized"}`` rather than failing the job.
"""
from __future__ import annotations

from typing import Any, Callable

from sqlmodel import select

from ..db import session_scope
from ..models import (
    AnalyticsSnapshot,
    Channel,
    ChannelAnalyticsSnapshot,
    Video,
    VideoStatus,
)
from ..services import youtube


def run_analytics(job_id: int, params: dict, emit: Callable, cancelled: Callable) -> dict:
    """Refresh analytics snapshots. ``params``: {"channel_id": int|None}."""
    params = params or {}
    channel_id = params.get("channel_id")

    # Fail fast (but gracefully) when YouTube isn't connected.
    status = youtube.auth_status()
    if not status.get("authorized"):
        emit(level="warn", stage="analytics",
             message=f"analytics skipped — YouTube not connected "
                     f"({status.get('reason','')}). Run scripts/auth_youtube.py.")
        return {"skipped": "not authorized"}

    # Collect the published videos to refresh (detached snapshots).
    with session_scope() as s:
        stmt = select(Video).where(
            Video.status == VideoStatus.PUBLISHED,
            Video.youtube_video_id.is_not(None),
        )
        if channel_id is not None:
            stmt = stmt.where(Video.channel_id == channel_id)
        videos = s.exec(stmt).all()
        for v in videos:
            s.expunge(v)

    if not videos:
        emit(level="info", stage="analytics",
             message="No published videos with a YouTube id to refresh.", progress=1.0)
        return {"updated": 0}

    emit(level="info", stage="analytics",
         message=f"Refreshing analytics for {len(videos)} video(s)…", progress=0.02)

    updated = 0
    channel_acc: dict[int, dict[str, Any]] = {}   # channel_id -> rolling totals
    total = len(videos)

    for i, video in enumerate(videos, start=1):
        if cancelled():
            emit(level="warn", stage="analytics", message="analytics cancelled")
            break

        yid = video.youtube_video_id
        try:
            stats = youtube.fetch_video_stats(yid)
        except Exception as e:  # noqa: BLE001 — one bad video shouldn't kill the run
            emit(level="warn", stage="analytics",
                 message=f"video #{video.id} ({yid}) stats failed: {e}")
            continue

        # ── derive CTR when impressions are available ──
        impressions = _int(stats.get("impressions"))
        views = _int(stats.get("views"))
        avp = _float(stats.get("avg_view_percentage"))   # local: snap is detached after commit
        ctr = _float(stats.get("ctr"))
        if not ctr and impressions > 0:
            ctr = round(views / impressions * 100.0, 3)

        snap = AnalyticsSnapshot(
            video_id=video.id,
            views=views,
            likes=_int(stats.get("likes")),
            comments=_int(stats.get("comments")),
            shares=_int(stats.get("shares")),
            watch_time_minutes=_float(stats.get("watch_time_minutes")),
            avg_view_duration_sec=_float(stats.get("avg_view_duration_sec")),
            avg_view_percentage=avp,
            impressions=impressions,
            ctr=ctr,
            subscribers_gained=_int(stats.get("subscribers_gained")),
            estimated_minutes_watched=_float(stats.get("estimated_minutes_watched")),
            raw=stats.get("raw", {}) or {},
        )
        with session_scope() as s:
            s.add(snap)

        # accumulate channel rollups
        if video.channel_id is not None:
            acc = channel_acc.setdefault(
                video.channel_id,
                {"views": 0, "watch": 0.0, "ext_id": None},
            )
            acc["views"] += views
            acc["watch"] += _float(stats.get("watch_time_minutes"))

        updated += 1
        emit(level="info", stage="analytics",
             message=f"{video.title or video.topic or video.id}: "
                     f"{views} views, {avp:.0f}% avg view",
             data={"video_id": video.id, "views": views},
             progress=0.02 + 0.9 * (i / total))

    # ── per-channel snapshots ──
    written_channels = 0
    for cid, acc in channel_acc.items():
        # Resolve the channel's external id so we can pull true totals.
        with session_scope() as s:
            ch = s.get(Channel, cid)
            ext_id = ch.youtube_channel_id if ch else None

        subs = 0
        total_views = acc["views"]
        watch = acc["watch"]
        try:
            ch_stats = youtube.fetch_channel_stats(ext_id)
            subs = _int(ch_stats.get("subscribers"))
            # Prefer YouTube's lifetime totals when present.
            total_views = _int(ch_stats.get("total_views")) or total_views
            watch = _float(ch_stats.get("total_watch_time_minutes")) or watch
            raw = ch_stats.get("raw", {}) or {}
        except Exception as e:  # noqa: BLE001
            emit(level="warn", stage="analytics",
                 message=f"channel #{cid} rollup partial: {e}")
            raw = {"video_rollup": acc}

        with session_scope() as s:
            s.add(ChannelAnalyticsSnapshot(
                channel_id=cid,
                subscribers=subs,
                total_views=total_views,
                total_watch_time_minutes=watch,
                raw=raw,
            ))
        written_channels += 1

    emit(level="success", stage="analytics",
         message=f"Analytics refreshed: {updated} video snapshot(s), "
                 f"{written_channels} channel snapshot(s).",
         data={"updated": updated, "channels": written_channels}, progress=1.0)

    return {"updated": updated, "channels": written_channels}


# ── numeric coercion helpers ───────────────────────────────────────────────
def _int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0
