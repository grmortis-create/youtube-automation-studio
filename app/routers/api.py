"""All REST endpoints for the control panel (one router, grouped by section)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from sqlmodel import select

from .. import schemas
from ..config import settings
from ..db import session_scope
from ..events import bus
from ..jobs import manager
from ..models import (AnalyticsSnapshot, Asset, Channel, ChannelAnalyticsSnapshot,
                      ChannelStatus, Insight, Job, JobType, PortfolioReview,
                      ResearchTopic, Script, Video, VideoStatus)
from ..providers.base import ensure_loaded, list_providers, pick

router = APIRouter(prefix="/api")


def dump(obj) -> dict:
    return obj.model_dump() if hasattr(obj, "model_dump") else dict(obj)


# ── system / config ──────────────────────────────────────────────────────
@router.get("/health")
def health():
    return {"ok": True, "app": settings.get("app_name"), "ts": datetime.utcnow().isoformat()}


@router.get("/stats")
def stats():
    with session_scope() as s:
        channels = s.exec(select(Channel)).all()
        videos = s.exec(select(Video)).all()
        by_status: dict[str, int] = {}
        for v in videos:
            by_status[v.status] = by_status.get(v.status, 0) + 1
        running = s.exec(select(Job).where(Job.status == "running")).all()
        insights = len(s.exec(select(Insight)).all())
        topics = len(s.exec(select(ResearchTopic).where(ResearchTopic.status == "suggested")).all())
        published = [v for v in videos if v.status == VideoStatus.PUBLISHED]
        return {
            "channels": len(channels),
            "active_channels": len([c for c in channels if c.status in (ChannelStatus.ACTIVE, ChannelStatus.SCALING, ChannelStatus.EXPERIMENTAL)]),
            "videos": len(videos),
            "videos_by_status": by_status,
            "published": len(published),
            "jobs_running": len(running),
            "insights": insights,
            "topic_ideas": topics,
        }


@router.get("/providers")
def providers():
    ensure_loaded()
    chosen = {cap: (pick(cap, settings.get(f"{cap}_priority")) or None) for cap in ("llm", "tts", "image", "stock")}
    return {
        "providers": list_providers(),
        "selected": {cap: (p.name if p else None) for cap, p in chosen.items()},
    }


@router.get("/settings")
def get_settings():
    data = settings.as_dict()
    keys = (data.get("keys") or {})
    data["keys"] = {k: ("set" if v else "") for k, v in keys.items()}
    return data


@router.post("/settings")
def update_settings(body: schemas.SettingsUpdate):
    settings.save_file(body.values)
    settings.reload()
    _reprobe()
    return {"ok": True}


@router.post("/settings/keys")
def set_key(body: schemas.KeyUpdate):
    settings.set_key(body.provider, body.value)
    _reprobe()
    return {"ok": True}


def _reprobe() -> None:
    """Forget the cached availability results so the next check reflects the change."""
    try:
        from ..providers.llm import invalidate_probes
        invalidate_probes()
    except Exception:  # noqa: BLE001
        pass


@router.get("/playbook")
def playbook():
    from ..knowledge.playbook import get_playbook, target_metrics
    return {"playbook": get_playbook(), "targets": target_metrics()}


@router.get("/voices")
def voices():
    ensure_loaded()
    p = pick("tts", settings.get("tts_priority"))
    try:
        return {"provider": p.name if p else None, "voices": p.voices() if p else []}
    except Exception as e:
        return {"provider": p.name if p else None, "voices": [], "error": str(e)}


@router.get("/youtube/status")
def youtube_status():
    try:
        from ..services import youtube
        return youtube.auth_status()
    except Exception as e:
        return {"authorized": False, "reason": str(e)}


# ── channels / portfolio ─────────────────────────────────────────────────
def _channel_quickstats(s, channel_id: int) -> dict:
    vids = s.exec(select(Video).where(Video.channel_id == channel_id)).all()
    published = [v for v in vids if v.status == VideoStatus.PUBLISHED]
    snaps = s.exec(select(AnalyticsSnapshot)).all()
    vid_ids = {v.id for v in vids}
    latest_by_video: dict[int, AnalyticsSnapshot] = {}
    for snap in snaps:
        if snap.video_id in vid_ids:
            cur = latest_by_video.get(snap.video_id)
            if not cur or snap.ts > cur.ts:
                latest_by_video[snap.video_id] = snap
    views = sum(x.views for x in latest_by_video.values())
    return {"videos": len(vids), "published": len(published), "total_views": views}


@router.get("/channels")
def list_channels():
    with session_scope() as s:
        chans = s.exec(select(Channel)).all()
        out = []
        for c in chans:
            d = dump(c)
            d["stats"] = _channel_quickstats(s, c.id)
            out.append(d)
        return out


@router.post("/channels")
def create_channel(body: schemas.ChannelCreate):
    with session_scope() as s:
        c = Channel(
            name=body.name, niche=body.niche, concept=body.concept,
            description=body.description, language=body.language, persona=body.persona,
            target_audience=body.target_audience,
            default_voice=body.default_voice or settings.get("default_voice"),
            visual_style=body.visual_style or "clean modern, high-contrast, cinematic",
            cadence_per_week=body.cadence_per_week,
            status=body.status or ChannelStatus.EXPERIMENTAL,
            priority=body.priority, trial_target_videos=body.trial_target_videos,
        )
        s.add(c); s.flush(); s.refresh(c)
        res = dump(c)
    bus.entity_update("channel", res)
    return res


@router.get("/channels/{cid}")
def get_channel(cid: int):
    with session_scope() as s:
        c = s.get(Channel, cid)
        if not c:
            raise HTTPException(404, "channel not found")
        vids = s.exec(select(Video).where(Video.channel_id == cid).order_by(Video.id.desc())).all()
        ins = s.exec(select(Insight).where(Insight.channel_id == cid).order_by(Insight.id.desc())).all()
        reviews = s.exec(select(PortfolioReview).where(PortfolioReview.channel_id == cid).order_by(PortfolioReview.id.desc())).all()
        casnap = s.exec(select(ChannelAnalyticsSnapshot).where(ChannelAnalyticsSnapshot.channel_id == cid).order_by(ChannelAnalyticsSnapshot.id.desc())).all()
        return {
            "channel": dump(c),
            "stats": _channel_quickstats(s, cid),
            "videos": [dump(v) for v in vids[:50]],
            "insights": [dump(i) for i in ins[:50]],
            "reviews": [dump(r) for r in reviews[:20]],
            "analytics": [dump(a) for a in casnap[:60]],
        }


@router.patch("/channels/{cid}")
def update_channel(cid: int, body: schemas.ChannelUpdate):
    with session_scope() as s:
        c = s.get(Channel, cid)
        if not c:
            raise HTTPException(404, "channel not found")
        for k, v in body.model_dump(exclude_none=True).items():
            setattr(c, k, v)
        c.updated_at = datetime.utcnow()
        s.add(c); s.flush(); s.refresh(c)
        res = dump(c)
    bus.entity_update("channel", res)
    return res


# ── Kids Studio ──────────────────────────────────────────────────────────
@router.get("/kids/{cid}/mascot")
def kids_mascot(cid: int):
    """Serve the channel's mascot character image for the Kids Studio tab."""
    from pathlib import Path
    from fastapi.responses import FileResponse
    with session_scope() as s:
        c = s.get(Channel, cid)
        path = (c.settings or {}).get("character_png") if c else None
    if not path or not Path(path).exists():
        raise HTTPException(404, "no mascot set")
    return FileResponse(path)


@router.post("/kids/{cid}/regen")
def kids_regen(cid: int, kind: str = "character"):
    """Regenerate the channel's mascot art ('character') or 'scene' (Pollinations) in
    the background; channel settings are updated when it finishes."""
    import threading
    with session_scope() as s:
        if not s.get(Channel, cid):
            raise HTTPException(404, "channel not found")

    def _work():
        try:
            from pathlib import Path  # noqa: F401
            from ..config import DATA_DIR
            from ..providers.image import PollinationsImage
            from ..services import puppet as _pup
            p = PollinationsImage()
            d = DATA_DIR / "characters" / f"channel_{cid}"
            d.mkdir(parents=True, exist_ok=True)
            if kind == "scene":
                p.generate("colorful cheerful children's cartoon background, sunny meadow with rolling "
                           "hills, big smiling sun, clouds, flowers, a rainbow, soft pastel colors, flat "
                           "vector illustration, no characters, wide", str(d / "scene.png"),
                           width=1920, height=1080)
                key, val = "scene_png", str(d / "scene.png")
            else:
                raw, out = str(d / "char_raw.png"), str(d / "char.png")
                p.generate("cute friendly baby dinosaur cartoon mascot named Roco, big sparkly eyes, round "
                           "chubby body, pastel green with yellow belly, kawaii children's cartoon, thick "
                           "outlines, full body front view, closed-mouth smile, isolated on a flat solid "
                           "bright green screen background, centered", raw, width=1024, height=1024)
                _pup.cutout(raw, out)
                key, val = "character_png", out
            with session_scope() as s2:
                c2 = s2.get(Channel, cid)
                st = dict(c2.settings or {}); st[key] = val; c2.settings = st; s2.add(c2)
        except Exception:
            pass

    threading.Thread(target=_work, daemon=True).start()
    return {"ok": True, "regenerating": kind}


@router.delete("/channels/{cid}")
def archive_channel(cid: int, hard: bool = False):
    with session_scope() as s:
        c = s.get(Channel, cid)
        if not c:
            raise HTTPException(404, "channel not found")
        if hard:
            s.delete(c)
            return {"ok": True, "deleted": True}
        c.status = ChannelStatus.ARCHIVED
        c.decision = "kill"
        s.add(c)
    bus.entity_update("channel", {"id": cid, "status": ChannelStatus.ARCHIVED})
    return {"ok": True, "archived": True}


@router.get("/portfolio")
def portfolio_overview():
    with session_scope() as s:
        chans = s.exec(select(Channel)).all()
        out = []
        for c in chans:
            d = dump(c)
            d["stats"] = _channel_quickstats(s, c.id)
            out.append(d)
        out.sort(key=lambda x: (x.get("health_score") or 0), reverse=True)
        return {"channels": out}


@router.post("/portfolio/review")
def portfolio_review():
    jid = manager.submit(JobType.PORTFOLIO, title="Portfolio review")
    return {"job_id": jid}


@router.get("/portfolio/reviews")
def portfolio_reviews(limit: int = 50):
    with session_scope() as s:
        rv = s.exec(select(PortfolioReview).order_by(PortfolioReview.id.desc())).all()
        return [dump(r) for r in rv[:limit]]


# ── videos ───────────────────────────────────────────────────────────────
@router.get("/videos")
def list_videos(channel_id: int | None = None, status: str | None = None,
                fmt: str | None = None, limit: int = 100):
    with session_scope() as s:
        q = select(Video).order_by(Video.id.desc())
        rows = s.exec(q).all()
        out = []
        for v in rows:
            if channel_id and v.channel_id != channel_id:
                continue
            if status and v.status != status:
                continue
            if fmt and v.fmt != fmt:
                continue
            out.append(dump(v))
            if len(out) >= limit:
                break
        return out


@router.post("/videos")
def create_video(body: schemas.VideoCreate):
    with session_scope() as s:
        ch = s.get(Channel, body.channel_id)
        if not ch:
            raise HTTPException(404, "channel not found")
        meta = dict(body.params or {})
        meta["publish"] = body.publish
        if body.make_short is not None:
            meta["make_short"] = body.make_short
        v = Video(channel_id=body.channel_id, topic=body.topic or "", title=body.title or "",
                  fmt=body.fmt, status=VideoStatus.IDEA,
                  privacy=body.privacy or settings.get("default_privacy", "private"),
                  research_topic_id=body.research_topic_id, meta=meta)
        s.add(v); s.flush(); s.refresh(v)
        vid = v.id
        title = v.title or v.topic or "Auto topic"
    jid = manager.submit(JobType.PIPELINE, title=f"Produce: {title}",
                         channel_id=body.channel_id, video_id=vid,
                         params={"publish": body.publish,
                                 "stop_after": body.stop_after or None})
    bus.entity_update("video", {"id": vid, "status": VideoStatus.IDEA})
    return {"video_id": vid, "job_id": jid}


@router.get("/videos/{vid}")
def get_video(vid: int):
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        script = s.exec(select(Script).where(Script.video_id == vid)).first()
        assets = s.exec(select(Asset).where(Asset.video_id == vid)).all()
        snaps = s.exec(select(AnalyticsSnapshot).where(AnalyticsSnapshot.video_id == vid).order_by(AnalyticsSnapshot.id)).all()
        return {
            "video": dump(v),
            "script": dump(script) if script else None,
            "assets": [dump(a) for a in assets],
            "analytics": [dump(a) for a in snaps],
        }


@router.delete("/videos/{vid}")
def delete_video(vid: int, files: bool = Query(False, description="also erase the rendered files")):
    """Delete a video and everything that points at it.

    Seven tables carry a video_id, so deleting the row alone always tripped the
    foreign-key constraint and returned a 500 — meaning no video that had ever
    been through the pipeline could be removed. Detach or delete the dependants
    first, in the right order.
    """
    from pathlib import Path as _Path
    from ..models import Clip, SocialPost   # the rest are imported at module level

    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        paths = [v.video_path, v.short_path, v.thumbnail_path]

        # Owned by the video — they mean nothing without it.
        for model in (Script, Asset, AnalyticsSnapshot):
            for row in s.exec(select(model).where(model.video_id == vid)).all():
                s.delete(row)
        # Worth keeping, but must let go: a job's history and a lesson learned
        # outlive the video they came from.
        for model in (Job, Insight, SocialPost):
            for row in s.exec(select(model).where(model.video_id == vid)).all():
                row.video_id = None
                s.add(row)
        for clip in s.exec(select(Clip).where(Clip.source_video_id == vid)).all():
            clip.source_video_id = None
            s.add(clip)
        s.flush()
        s.delete(v)

    removed = 0
    if files:
        for p in paths:
            if not p:
                continue
            try:
                fp = _Path(p)
                if fp.is_file():
                    fp.unlink()
                    removed += 1
            except OSError:
                pass
    return {"ok": True, "deleted": vid, "files_removed": removed}


@router.post("/videos/{vid}/rerun")
def rerun_video(vid: int):
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        v.status = VideoStatus.IDEA
        s.add(v)
        cid, title = v.channel_id, (v.title or v.topic)
    jid = manager.submit(JobType.PIPELINE, title=f"Re-run: {title}", channel_id=cid, video_id=vid)
    return {"job_id": jid}


@router.post("/videos/{vid}/resume")
def resume_video(vid: int):
    """Continue an unfinished video from where it stopped (skips stages already done)."""
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        cid, title = v.channel_id, (v.title or v.topic)
    jid = manager.submit(JobType.PIPELINE, title=f"Resume: {title}", channel_id=cid, video_id=vid,
                         params={"resume": True})
    return {"job_id": jid}


@router.post("/videos/resume_unfinished")
def resume_unfinished(channel_id: int | None = None):
    """Resume EVERY unfinished video (scripted/voiced/assembled, no rendered file)."""
    unfinished = {VideoStatus.SCRIPTED, VideoStatus.VOICED, VideoStatus.ASSEMBLED}
    with session_scope() as s:
        targets = [(v.id, v.channel_id, v.title or v.topic) for v in s.exec(select(Video)).all()
                   if v.status in unfinished and not v.video_path
                   and (channel_id is None or v.channel_id == channel_id)]
    jobs = [manager.submit(JobType.PIPELINE, title=f"Resume: {t}", channel_id=cid, video_id=vid,
                           params={"resume": True}) for vid, cid, t in targets]
    return {"resumed": len(jobs), "job_ids": jobs}


@router.post("/videos/{vid}/upload")
def upload_video(vid: int, body: schemas.UploadRequest):
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
    jid = manager.submit(JobType.UPLOAD, title=f"Upload video {vid}", video_id=vid,
                         params={"privacy": body.privacy, "publish_short": body.publish_short})
    return {"job_id": jid}


@router.get("/videos/{vid}/file")
def video_file(vid: int, kind: str = Query("video", pattern="^(video|short|thumbnail)$")):
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        path = {"video": v.video_path, "short": v.short_path, "thumbnail": v.thumbnail_path}.get(kind)
    if not path or not Path(path).exists():
        raise HTTPException(404, f"{kind} not available")
    media = "image/jpeg" if kind == "thumbnail" else "video/mp4"
    return FileResponse(path, media_type=media)


# ── research topics ──────────────────────────────────────────────────────
@router.get("/topics")
def list_topics(channel_id: int | None = None, status: str | None = None, limit: int = 100):
    with session_scope() as s:
        rows = s.exec(select(ResearchTopic).order_by(ResearchTopic.id.desc())).all()
        out = []
        for t in rows:
            if channel_id and t.channel_id != channel_id:
                continue
            if status and t.status != status:
                continue
            out.append(dump(t))
            if len(out) >= limit:
                break
        return out


@router.post("/research")
def run_research(body: schemas.ResearchRequest):
    jid = manager.submit(JobType.RESEARCH, title="Research topics",
                         channel_id=body.channel_id, params={"n": body.n})
    return {"job_id": jid}


@router.patch("/topics/{tid}")
def update_topic(tid: int, status: str):
    with session_scope() as s:
        t = s.get(ResearchTopic, tid)
        if not t:
            raise HTTPException(404, "topic not found")
        t.status = status
        s.add(t)
    return {"ok": True}


@router.post("/topics/{tid}/produce")
def produce_topic(tid: int, body: schemas.ProduceTopicRequest):
    with session_scope() as s:
        t = s.get(ResearchTopic, tid)
        if not t:
            raise HTTPException(404, "topic not found")
        t.status = "used"
        s.add(t)
        v = Video(channel_id=t.channel_id, topic=t.title, title=t.title, fmt=body.fmt or t.fmt,
                  status=VideoStatus.IDEA, research_topic_id=tid,
                  meta={"angle": t.angle, "keywords": t.keywords, "publish": body.publish})
        s.add(v); s.flush(); s.refresh(v)
        vid, cid = v.id, v.channel_id
    jid = manager.submit(JobType.PIPELINE, title=f"Produce: {t.title}", channel_id=cid,
                         video_id=vid, params={"publish": body.publish})
    return {"video_id": vid, "job_id": jid}


# ── insights ─────────────────────────────────────────────────────────────
@router.get("/insights")
def list_insights(channel_id: int | None = None, limit: int = 200):
    with session_scope() as s:
        rows = s.exec(select(Insight).order_by(Insight.id.desc())).all()
        out = []
        for i in rows:
            if channel_id and i.channel_id != channel_id:
                continue
            out.append(dump(i))
            if len(out) >= limit:
                break
        return out


@router.patch("/insights/{iid}")
def update_insight(iid: int, body: schemas.InsightUpdate):
    with session_scope() as s:
        i = s.get(Insight, iid)
        if not i:
            raise HTTPException(404, "insight not found")
        if body.active is not None:
            i.active = body.active
        if body.weight is not None:
            i.weight = body.weight
        s.add(i)
    return {"ok": True}


# ── analytics ────────────────────────────────────────────────────────────
@router.get("/analytics/channel/{cid}")
def channel_analytics(cid: int):
    with session_scope() as s:
        snaps = s.exec(select(ChannelAnalyticsSnapshot).where(ChannelAnalyticsSnapshot.channel_id == cid).order_by(ChannelAnalyticsSnapshot.id)).all()
        return [dump(x) for x in snaps]


@router.get("/analytics/video/{vid}")
def video_analytics(vid: int):
    with session_scope() as s:
        snaps = s.exec(select(AnalyticsSnapshot).where(AnalyticsSnapshot.video_id == vid).order_by(AnalyticsSnapshot.id)).all()
        return [dump(x) for x in snaps]


@router.post("/analytics/pull")
def pull_analytics(body: schemas.AnalyticsPullRequest):
    jid = manager.submit(JobType.ANALYTICS, title="Pull analytics", channel_id=body.channel_id,
                         params={"channel_id": body.channel_id})
    return {"job_id": jid}


@router.post("/learn")
def run_learn(channel_id: int | None = None):
    jid = manager.submit(JobType.LEARN, title="Learn from analytics", channel_id=channel_id,
                         params={"channel_id": channel_id})
    return {"job_id": jid}


# ── jobs ─────────────────────────────────────────────────────────────────
@router.get("/jobs")
def list_jobs(status: str | None = None, limit: int = 60):
    with session_scope() as s:
        rows = s.exec(select(Job).order_by(Job.id.desc())).all()
        out = []
        for j in rows:
            if status and j.status != status:
                continue
            out.append(dump(j))
            if len(out) >= limit:
                break
        return out


@router.get("/jobs/{jid}")
def get_job(jid: int):
    from ..models import JobEvent
    with session_scope() as s:
        j = s.get(Job, jid)
        if not j:
            raise HTTPException(404, "job not found")
        events = s.exec(select(JobEvent).where(JobEvent.job_id == jid).order_by(JobEvent.id)).all()
        return {"job": dump(j), "events": [dump(e) for e in events[-400:]]}


@router.get("/activity")
def recent_activity(limit: int = 200):
    """Recent pipeline events across ALL jobs so the Live Activity panel and log
    console survive a page refresh (the WebSocket only streams brand-new events)."""
    from ..models import JobEvent
    limit = max(1, min(1000, limit))
    with session_scope() as s:
        evs = s.exec(select(JobEvent).order_by(JobEvent.id.desc()).limit(limit)).all()
        # Serialize INSIDE the session — accessing ORM attrs after it closes raises
        # DetachedInstanceError.
        out = [{"ts": (e.ts.isoformat() if e.ts else None), "level": e.level,
                "stage": e.stage, "message": e.message} for e in evs]
    out.reverse()  # chronological: oldest first
    return out


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: int):
    ok = manager.cancel(jid)
    return {"ok": ok}


# ── autopilot ────────────────────────────────────────────────────────────
@router.post("/autopilot")
def autopilot(body: schemas.AutopilotRequest):
    job_ids = []
    with session_scope() as s:
        ch = s.get(Channel, body.channel_id)
        if not ch:
            raise HTTPException(404, "channel not found")
    for _ in range(max(1, body.count)):
        with session_scope() as s:
            v = Video(channel_id=body.channel_id, fmt=body.fmt, status=VideoStatus.IDEA,
                      privacy=settings.get("default_privacy", "private"),
                      meta={"auto_topic": True, "publish": body.publish})
            s.add(v); s.flush(); s.refresh(v)
            vid = v.id
        job_ids.append(manager.submit(JobType.PIPELINE, title="Autopilot video",
                                      channel_id=body.channel_id, video_id=vid,
                                      params={"publish": body.publish, "auto_topic": True}))
    return {"job_ids": job_ids}


# ── automation: approval queue, YouTube connect, scheduling, batch ────────
@router.post("/youtube/connect")
def youtube_connect():
    from ..config import CONFIG_DIR
    from ..services import youtube
    st = youtube.auth_status()
    if st.get("authorized"):
        return {"ok": True, "already": True, "channel": st.get("channel")}
    if not (CONFIG_DIR / "client_secret.json").exists():
        raise HTTPException(400, "Missing config/client_secret.json. In Google Cloud: enable YouTube Data API v3 "
                                 "+ YouTube Analytics API, create an OAuth client of type 'Desktop app', download "
                                 "the JSON to config/client_secret.json, then click Connect again.")
    import threading

    def _run():
        try:
            youtube.run_oauth_flow()
        except Exception as e:  # noqa: BLE001
            import logging
            logging.getLogger("youtube").warning("oauth flow failed: %s", e)

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "started": True,
            "message": "A browser window should open on this machine — sign in and authorize, then refresh status."}


@router.get("/queue")
def approval_queue(channel_id: int | None = None):
    """Videos that are rendered and awaiting your review/approval (not yet uploaded)."""
    with session_scope() as s:
        rows = s.exec(select(Video).order_by(Video.id.desc())).all()
        out = []
        for v in rows:
            if v.youtube_video_id:
                continue
            if v.status not in (VideoStatus.READY, VideoStatus.ASSEMBLED, VideoStatus.SCHEDULED):
                continue
            if channel_id and v.channel_id != channel_id:
                continue
            out.append(dump(v))
        return out


@router.post("/videos/{vid}/approve")
def approve_video(vid: int, body: schemas.ApproveRequest):
    from ..services import youtube
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        v.approved = True
        v.approved_at = datetime.utcnow()
        if body.privacy:
            v.privacy = body.privacy
        if body.schedule_at:
            v.scheduled_at = body.schedule_at
            v.status = VideoStatus.SCHEDULED
        s.add(v)
        ready = v.status in (VideoStatus.READY, VideoStatus.ASSEMBLED, VideoStatus.SCHEDULED)
        already = bool(v.youtube_video_id)
        privacy = v.privacy
    bus.entity_update("video", {"id": vid, "approved": True})
    res = {"ok": True, "approved": True}
    auto = bool(settings.get("auto_publish_approved", False))
    authorized = youtube.auth_status().get("authorized")
    if body.schedule_at:
        res["note"] = "Approved & scheduled — the scheduler will upload it at the chosen time."
    elif auto and ready and not already and authorized:
        res["upload_job"] = manager.submit(JobType.UPLOAD, title=f"Auto-upload: video {vid}", video_id=vid,
                                            params={"privacy": privacy, "publish_short": body.publish_short})
        res["note"] = "Approved — uploading now."
    elif auto and not authorized:
        res["note"] = "Approved. Connect YouTube in Settings to auto-upload."
    else:
        res["note"] = "Approved. Enable 'Auto-publish approved' in Settings (or click Upload) to publish."
    return res


@router.post("/videos/{vid}/reject")
def reject_video(vid: int):
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        v.approved = False
        v.approved_at = None
        s.add(v)
    bus.entity_update("video", {"id": vid, "approved": False})
    return {"ok": True}


@router.post("/channels/{cid}/regenerate")
def regenerate_channel(cid: int, limit: int = 50):
    """Re-render every video on a channel with the current pipeline (smooth motion,
    real images, SEO). Existing scripts are reused — only voice/visuals/render run."""
    with session_scope() as s:
        if not s.get(Channel, cid):
            raise HTTPException(404, "channel not found")
        vids = s.exec(select(Video).where(Video.channel_id == cid).order_by(Video.id)).all()[:limit]
        targets = [(v.id, v.title or v.topic) for v in vids]
        for v in vids:
            v.status = VideoStatus.IDEA
            s.add(v)
    jobs = [manager.submit(JobType.PIPELINE, title=f"Re-render: {t}", channel_id=cid, video_id=vid)
            for vid, t in targets]
    return {"job_ids": jobs, "count": len(jobs)}


@router.post("/channels/{cid}/produce_topics")
def produce_topics(cid: int, body: schemas.BulkProduceRequest):
    """Produce N new videos from this channel's top suggested research topics."""
    created = []
    with session_scope() as s:
        if not s.get(Channel, cid):
            raise HTTPException(404, "channel not found")
        topics = s.exec(select(ResearchTopic).where(ResearchTopic.channel_id == cid,
                        ResearchTopic.status == "suggested").order_by(ResearchTopic.opportunity.desc())).all()
        for t in topics[:max(1, body.count)]:
            t.status = "used"
            s.add(t)
            v = Video(channel_id=cid, topic=t.title, title=t.title, fmt=body.fmt,
                      status=VideoStatus.IDEA, research_topic_id=t.id,
                      privacy=settings.get("default_privacy", "private"),
                      meta={"angle": t.angle, "keywords": t.keywords, "publish": body.publish,
                            "outline": (t.meta or {}).get("outline")})
            s.add(v); s.flush(); s.refresh(v)
            created.append((v.id, t.title))
    jobs = [manager.submit(JobType.PIPELINE, title=f"Produce: {t}", channel_id=cid, video_id=vid,
                           params={"publish": body.publish}) for vid, t in created]
    return {"job_ids": jobs, "count": len(jobs)}


@router.get("/schedule/suggest")
def schedule_suggest(count: int = 6):
    from ..services import schedule as sched
    return sched.suggest_slots(count)


@router.get("/schedule/strategy")
def schedule_strategy():
    from ..services import schedule as sched
    return sched.get_strategy()


# ── research helpers + usage ──────────────────────────────────────────────
@router.get("/keywords")
def keywords(q: str):
    """Free YouTube keyword/autocomplete ideas (real search demand signal, no key)."""
    import json as _json
    import httpx
    try:
        r = httpx.get("https://suggestqueries.google.com/complete/search",
                      params={"client": "firefox", "ds": "yt", "q": q}, timeout=10,
                      headers={"User-Agent": "Mozilla/5.0"})
        data = _json.loads(r.text)
        sugg = data[1] if isinstance(data, list) and len(data) > 1 else []
        return {"query": q, "suggestions": sugg}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"keyword lookup failed: {e}")


@router.post("/channels/{cid}/music")
def channel_music(cid: int, mood: str = "dark", count: int = 4):
    """Download a royalty-free music bed (by mood) for a channel + set attribution."""
    from ..services import music
    with session_scope() as s:
        if not s.get(Channel, cid):
            raise HTTPException(404, "channel not found")
    saved = music.download_mood(mood, music.channel_music_dir(cid), count=count)
    attr = music.attribution_text(saved)
    with session_scope() as s:
        c = s.get(Channel, cid)
        st = dict(c.settings or {})
        st["music_mood"] = mood
        st["music_attribution"] = attr
        c.settings = st
        s.add(c)
    return {"ok": True, "mood": mood, "tracks": saved, "attribution": attr}


@router.post("/channels/{cid}/broll")
def channel_broll(cid: int, enabled: bool = True):
    """Toggle real-motion video b-roll for a channel (needs a Pexels/Pixabay key)."""
    with session_scope() as s:
        c = s.get(Channel, cid)
        if not c:
            raise HTTPException(404, "channel not found")
        st = dict(c.settings or {})
        st["video_broll"] = bool(enabled)
        c.settings = st
        s.add(c)
    return {"ok": True, "video_broll": bool(enabled)}


@router.get("/usage")
def usage():
    """Generation usage (computed from stored assets) + cost ($0 on free providers)."""
    with session_scope() as s:
        kinds: dict[str, int] = {}
        for a in s.exec(select(Asset)).all():
            kinds[a.kind] = kinds.get(a.kind, 0) + 1
        scripts = s.exec(select(Script)).all()
        words = sum((sc.word_count or 0) for sc in scripts)
        uploads = sum(1 for j in s.exec(select(Job)).all() if j.type == "upload" and j.status == "succeeded")
    return {
        "images": kinds.get("image", 0), "audio_clips": kinds.get("audio", 0),
        "thumbnails": kinds.get("thumbnail", 0), "renders": kinds.get("video", 0),
        "scripts": len(scripts), "words_written": words, "uploads": uploads,
        "estimated_cost_usd": 0.0,
        "note": "All generation runs on FREE providers (edge-tts voice, Pexels/Pollinations images, "
                "local ffmpeg) — $0 marginal cost.",
    }
