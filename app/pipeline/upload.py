"""UploadStage — publish the finished video (+ optional Short) to YouTube.

Runs LAST in the pipeline. It is *optional* and degrades gracefully:

  * If neither the video nor the job requested publishing -> emit info + skip.
  * If YouTube isn't connected -> emit warn + skip (never fail the pipeline).
  * Otherwise upload ``Video.video_path`` (and ``short_path`` when present and
    ``publish_short`` requested) with the script's title/description/tags and
    appended hashtags, the chosen privacy, and the generated thumbnail.

On success it records ``youtube_video_id`` and flips the Video to
PUBLISHED (or SCHEDULED when ``scheduled_at`` is set), stamping ``published_at``.

Also exposes ``run_upload_job`` — the standalone JobType.UPLOAD handler that
publishes an already-rendered video on demand.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..db import session_scope
from ..models import Channel, Job, Script, Video, VideoStatus
from ..services import captions, youtube
from .base import PipelineContext, Stage


# ── shared description builder ─────────────────────────────────────────────
def _compose_description(video: Video, script: Script | None) -> str:
    """Build the upload description: script body + hashtags appended once."""
    desc = (script.description if script and script.description else video.description) or ""
    hashtags = (script.hashtags if script else None) or []
    # keep only properly formed, de-duplicated hashtags
    clean: list[str] = []
    seen = set()
    for h in hashtags:
        h = (h or "").strip()
        if not h:
            continue
        if not h.startswith("#"):
            h = "#" + h.lstrip("#")
        key = h.lower()
        if key in seen:
            continue
        seen.add(key)
        clean.append(h)
    if clean:
        desc = (desc.rstrip() + "\n\n" + " ".join(clean[:15])).strip()
    return desc[:4900]  # YouTube description hard cap is 5000 chars


def _load_script(video_id: int) -> Script | None:
    """Return the most recent Script row for a video (detached), or None."""
    from sqlmodel import select
    with session_scope() as s:
        row = s.exec(
            select(Script).where(Script.video_id == video_id)
            .order_by(Script.id.desc())
        ).first()
        if row:
            s.expunge(row)
        return row


def _load_channel(channel_id: int | None) -> Channel | None:
    """Return the Video's owning Channel (detached) or None."""
    if not channel_id:
        return None
    with session_scope() as s:
        ch = s.get(Channel, channel_id)
        if ch:
            s.expunge(ch)
        return ch


def _publish_captions(youtube_video_id: str, video_id: int, *,
                      emit: Callable, stage: str) -> None:
    """Best-effort: build an SRT from word timings (or the .ass track) and upload
    it to the published video. A captions failure never fails the publish."""
    try:
        srt_path = captions.build_srt_for_video(video_id)
        if not srt_path:
            emit(level="info", stage=stage,
                 message="captions skipped (no word timings or caption track found)")
            return
        result = captions.upload_captions(youtube_video_id, srt_path, language="en")
        if result:
            emit(level="success", stage=stage,
                 message="captions uploaded",
                 data={"caption_id": result.get("id"), "srt": srt_path})
        else:
            emit(level="warn", stage=stage,
                 message="captions upload skipped (YouTube rejected or not connected)")
    except Exception as e:  # noqa: BLE001 — captions must never break publishing
        emit(level="warn", stage=stage, message=f"captions step failed: {e}")


def _add_to_series_playlist(youtube_video_id: str, channel: Channel | None, *,
                            emit: Callable, stage: str) -> None:
    """Best-effort: add the published video to the channel's series playlist.

    Uses ``channel.settings['playlist_id']`` if present, else finds-or-creates a
    playlist named after the channel and persists the id back onto the channel
    so the whole series collects under one playlist (boosts session watch time).
    A playlist failure never fails the publish."""
    if channel is None or not channel.id:
        return
    try:
        settings = dict(channel.settings or {})
        playlist_id = settings.get("playlist_id")
        playlist_title = channel.name or "Uploads"

        if not playlist_id:
            playlist_id = youtube.ensure_playlist(playlist_title)
            if playlist_id:
                # Persist the new playlist id back onto the channel.
                with session_scope() as s:
                    ch = s.get(Channel, channel.id)
                    if ch is not None:
                        new_settings = dict(ch.settings or {})
                        new_settings["playlist_id"] = playlist_id
                        ch.settings = new_settings
                        ch.updated_at = datetime.utcnow()
                        s.add(ch)

        if not playlist_id:
            emit(level="info", stage=stage,
                 message="playlist skipped (could not resolve a playlist)")
            return

        youtube.add_to_playlist(playlist_id, youtube_video_id)
        emit(level="success", stage=stage,
             message=f"added to playlist '{playlist_title}'",
             data={"playlist_id": playlist_id})
    except Exception as e:  # noqa: BLE001 — playlist must never break publishing
        emit(level="warn", stage=stage, message=f"playlist step failed: {e}")


def _do_upload(
    *,
    video: Video,
    emit: Callable,
    stage: str,
    publish_short: bool,
    channel: Channel | None = None,
) -> dict[str, Any]:
    """Core publish routine shared by the stage and the standalone job.

    Returns ``{"video_id","url"}`` (with optional ``short_video_id``/``short_url``)
    or ``{"skipped": reason}``. Persists DB changes. Never raises for the
    'not connected' case.
    """
    status = youtube.auth_status()
    if not status.get("authorized"):
        reason = ("YouTube not connected — run scripts/auth_youtube.py "
                  f"({status.get('reason','')})")
        emit(level="warn", stage=stage, message=f"upload skipped ({reason})")
        return {"skipped": reason}

    main_path = video.video_path
    if not main_path or not Path(main_path).exists():
        reason = "no rendered video file to upload"
        emit(level="warn", stage=stage, message=f"upload skipped ({reason})")
        return {"skipped": reason}

    script = _load_script(video.id)
    title = (script.title_options[0] if script and script.title_options
             else None) or video.title or video.topic or "Untitled"
    description = _compose_description(video, script)
    tags = (video.tags or (script.tags if script else None) or [])
    privacy = video.privacy or "private"
    thumb = video.thumbnail_path if video.thumbnail_path and Path(
        str(video.thumbnail_path)).exists() else None

    # Scheduling: if a future publish time is set, hand it to YouTube.
    publish_at = None
    scheduled = False
    if video.scheduled_at and video.scheduled_at > datetime.utcnow():
        publish_at = video.scheduled_at
        scheduled = True

    emit(level="info", stage=stage,
         message=f"Uploading “{title}” ({privacy}{', scheduled' if scheduled else ''})…")

    result = youtube.upload_video(
        main_path,
        title=title,
        description=description,
        tags=tags,
        privacy=privacy,
        thumbnail_path=thumb,
        publish_at=publish_at,
    )
    video_id = result["video_id"]
    url = result["url"]

    # Optionally publish the derived Short as its own upload.
    short_info: dict[str, Any] = {}
    if publish_short and video.short_path and Path(str(video.short_path)).exists():
        try:
            short_title = title if title.lower().endswith("#shorts") else f"{title} #Shorts"
            short_desc = (description + "\n\n#Shorts").strip()[:4900]
            short_tags = list(tags)
            if "shorts" not in [t.lower() for t in short_tags]:
                short_tags = ["Shorts", *short_tags]
            s_res = youtube.upload_video(
                video.short_path,
                title=short_title[:100],
                description=short_desc,
                tags=short_tags,
                privacy=privacy,
                thumbnail_path=thumb,
                publish_at=publish_at,
            )
            short_info = {"short_video_id": s_res["video_id"], "short_url": s_res["url"]}
            emit(level="success", stage=stage,
                 message=f"Short published → {s_res['url']}", data=short_info)
        except Exception as e:  # noqa: BLE001 — a failed Short must not undo the main upload
            emit(level="warn", stage=stage, message=f"Short upload failed: {e}")

    # Persist the new published/scheduled state.
    with session_scope() as s:
        v = s.get(Video, video.id)
        if v:
            v.youtube_video_id = video_id
            if scheduled:
                v.status = VideoStatus.SCHEDULED
            else:
                v.status = VideoStatus.PUBLISHED
                v.published_at = datetime.utcnow()
            v.updated_at = datetime.utcnow()
            meta = dict(v.meta or {})
            meta["youtube_url"] = url
            if short_info.get("short_url"):
                meta["short_youtube_url"] = short_info["short_url"]
                meta["short_youtube_video_id"] = short_info["short_video_id"]
            v.meta = meta
            s.add(v)

    emit(level="success", stage=stage,
         message=f"{'Scheduled' if scheduled else 'Published'} → {url}",
         data={"video_id": video_id, "url": url, **short_info})

    # ── post-publish enrichment (best-effort; never fails the publish) ──────
    # 1) Upload word-synced captions so YouTube indexes the transcript.
    _publish_captions(video_id, video.id, emit=emit, stage=stage)
    # 2) Collect the video under the channel's series playlist.
    if channel is None:
        channel = _load_channel(video.channel_id)
    _add_to_series_playlist(video_id, channel, emit=emit, stage=stage)

    return {"video_id": video_id, "url": url, **short_info}


# ── pipeline stage ─────────────────────────────────────────────────────────
class UploadStage(Stage):
    name = "upload"
    weight = 1.0
    optional = True

    async def run(self, ctx: PipelineContext) -> None:
        # Has publishing been requested (per-video meta OR per-job params)?
        want_meta = bool((ctx.video.meta or {}).get("publish"))
        want_job = bool((ctx.job.params or {}).get("publish")) if ctx.job else False
        if not want_meta and not want_job:
            ctx.emit(level="info", stage=self.name,
                     message="upload skipped (publish not requested)")
            return

        publish_short = bool((ctx.video.meta or {}).get("publish_short",
                             (ctx.job.params or {}).get("publish_short", False)
                             if ctx.job else False))

        # Run the blocking upload off the event loop.
        await asyncio.to_thread(
            _do_upload,
            video=ctx.video,
            emit=ctx.emit,
            stage=self.name,
            publish_short=publish_short,
            channel=ctx.channel,
        )


# ── standalone JobType.UPLOAD handler ──────────────────────────────────────
def run_upload_job(job_id: int, params: dict, emit: Callable, cancelled: Callable) -> dict:
    """Publish an already-rendered video on demand.

    ``params``: {"privacy": str|None, "publish_short": bool}. The target video
    comes from ``Job.video_id``. Returns ``{"video_id","url"}`` or
    ``{"skipped": reason}``.
    """
    params = params or {}

    # Resolve the target video (and apply a privacy override if supplied).
    with session_scope() as s:
        job = s.get(Job, job_id)
        video_id = job.video_id if job else None
        if not video_id:
            emit(level="error", stage="upload", message="upload job has no video_id")
            return {"skipped": "no video_id on job"}
        v = s.get(Video, video_id)
        if v is None:
            emit(level="error", stage="upload", message=f"video {video_id} not found")
            return {"skipped": f"video {video_id} not found"}
        if params.get("privacy"):
            v.privacy = str(params["privacy"])
            s.add(v)
            s.flush()
        s.refresh(v)
        s.expunge(v)
        video = v

    if cancelled():
        emit(level="warn", stage="upload", message="upload cancelled before start")
        return {"skipped": "cancelled"}

    emit(level="info", stage="upload",
         message=f"Standalone upload for video #{video.id}", progress=0.1)

    result = _do_upload(
        video=video,
        emit=emit,
        stage="upload",
        publish_short=bool(params.get("publish_short", False)),
    )
    emit(level="info", stage="upload", message="upload job finished", progress=1.0)
    return result
