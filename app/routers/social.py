"""Social publishing API — accounts, posts, scheduling, A/B, metrics, calendar.

Backs the Publish + Analytics tabs. Publishing/metrics run through the job manager
(JobType.PUBLISH / SOCIAL_METRICS) so they stream progress to the live activity log.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from ..config import settings
from ..db import session_scope
from ..jobs import manager
from ..models import JobType, SocialAccount, SocialMetric, SocialPost
from ..services import besttime, social_publish

router = APIRouter(prefix="/api")


def _dump(o):
    return o.model_dump() if hasattr(o, "model_dump") else dict(o)


# ── platform connection status ─────────────────────────────────────────────
@router.get("/social/status")
def social_status():
    try:
        from ..services import platforms
        return {"platforms": platforms.status_all(),
                "available": platforms.available_platforms(),
                "enabled": settings.get("platforms_enabled", []),
                "autopublish": bool(settings.get("social_autopublish", False))}
    except Exception as e:  # noqa: BLE001
        return {"platforms": {}, "error": str(e),
                "enabled": settings.get("platforms_enabled", []),
                "autopublish": bool(settings.get("social_autopublish", False))}


# ── accounts ───────────────────────────────────────────────────────────────
@router.get("/social/accounts")
def list_accounts():
    with session_scope() as s:
        return [_dump(a) for a in s.exec(select(SocialAccount).order_by(SocialAccount.id)).all()]


@router.post("/social/accounts")
def create_account(payload: dict):
    with session_scope() as s:
        a = SocialAccount(platform=payload.get("platform", "youtube"),
                          handle=payload.get("handle", ""),
                          display_name=payload.get("display_name", ""),
                          channel_id=payload.get("channel_id"),
                          auto_publish=bool(payload.get("auto_publish", False)),
                          status=payload.get("status", "manual"),
                          settings=payload.get("settings", {}) or {},
                          meta=payload.get("meta", {}) or {})
        s.add(a)
        s.flush()
        s.refresh(a)
        return _dump(a)


@router.patch("/social/accounts/{aid}")
def update_account(aid: int, payload: dict):
    with session_scope() as s:
        a = s.get(SocialAccount, aid)
        if not a:
            raise HTTPException(404, "account not found")
        for k in ("handle", "display_name", "status", "platform"):
            if k in payload:
                setattr(a, k, payload[k])
        if "auto_publish" in payload:
            a.auto_publish = bool(payload["auto_publish"])
        if "channel_id" in payload:
            a.channel_id = payload["channel_id"]
        if "settings" in payload:
            a.settings = {**(a.settings or {}), **(payload["settings"] or {})}
        a.updated_at = datetime.utcnow()
        s.add(a)
        s.flush()
        s.refresh(a)
        return _dump(a)


@router.delete("/social/accounts/{aid}")
def delete_account(aid: int):
    with session_scope() as s:
        a = s.get(SocialAccount, aid)
        if a:
            s.delete(a)
    return {"deleted": aid}


# ── connect / disconnect credentials (add tokens later) ─────────────────────
_KEYPROV = {"tiktok": "tiktok", "instagram": "instagram", "facebook": "facebook", "youtube": "youtube"}


@router.post("/social/connect")
def connect(payload: dict):
    """Save a platform's credentials so it flips from manual → auto. Stores the
    token via settings.set_key and the platform-specific IDs via the settings file
    (exactly what the adapters read). YouTube uses the existing OAuth flow."""
    plat = payload.get("platform")
    f = payload.get("fields", {}) or {}
    if not plat:
        raise HTTPException(400, "platform required")
    tok = (f.get("token") or "").strip()
    if plat == "tiktok" and tok:
        settings.set_key("tiktok", tok)
    elif plat == "instagram":
        if tok:
            settings.set_key("instagram", tok)
            settings.set_key("meta", tok)
        if f.get("ig_user_id"):
            settings.save_file({"ig_user_id": str(f["ig_user_id"])})
    elif plat == "facebook":
        if tok:
            settings.set_key("facebook", tok)
        upd = {}
        if f.get("page_id"):
            upd["page_id"] = str(f["page_id"])
        if f.get("page_access_token"):
            upd["page_access_token"] = str(f["page_access_token"])
        if upd:
            settings.save_file(upd)
    settings.reload()
    handle = (f.get("handle") or "").strip()
    with session_scope() as s:
        a = s.exec(select(SocialAccount).where(SocialAccount.platform == plat)).first()
        if not a:
            a = SocialAccount(platform=plat)
        if handle:
            a.handle = handle
        a.status = "connected"
        a.updated_at = datetime.utcnow()
        s.add(a)
    return social_status()


@router.post("/social/disconnect")
def disconnect(payload: dict):
    plat = payload.get("platform")
    prov = _KEYPROV.get(plat, plat)
    if prov:
        settings.set_key(prov, "")
    if plat == "instagram":
        settings.set_key("meta", "")
    settings.reload()
    with session_scope() as s:
        for a in s.exec(select(SocialAccount).where(SocialAccount.platform == plat)).all():
            s.delete(a)
    return social_status()


# ── posts ──────────────────────────────────────────────────────────────────
@router.get("/social/posts")
def list_posts(status: str | None = None, platform: str | None = None,
               variant_group: str | None = None, limit: int = 300):
    with session_scope() as s:
        rows = s.exec(select(SocialPost).order_by(SocialPost.id.desc())).all()
        out = []
        for p in rows:
            if status and p.status != status:
                continue
            if platform and p.platform != platform:
                continue
            if variant_group and p.variant_group != variant_group:
                continue
            out.append(_dump(p))
            if len(out) >= limit:
                break
    return out


@router.post("/social/posts")
def create_post(payload: dict):
    platform = payload.get("platform")
    if not platform:
        raise HTTPException(400, "platform required")
    when = None
    if payload.get("scheduled_at"):
        when = social_publish._iso_to_naive_utc(payload["scheduled_at"])
    elif payload.get("schedule"):
        slot = besttime.best_slot(platform)
        when = social_publish._iso_to_naive_utc(slot["iso"]) if slot else None
    pid = social_publish.create_post(
        platform=platform, clip_id=payload.get("clip_id"), video_id=payload.get("video_id"),
        account_id=payload.get("account_id"), media_path=payload.get("media_path", ""),
        title=payload.get("title", ""), caption=payload.get("caption", ""),
        hashtags=payload.get("hashtags", []), scheduled_at=when, meta=payload.get("meta", {}))
    with session_scope() as s:
        return _dump(s.get(SocialPost, pid))


@router.patch("/social/posts/{pid}")
def update_post(pid: int, payload: dict):
    with session_scope() as s:
        p = s.get(SocialPost, pid)
        if not p:
            raise HTTPException(404, "post not found")
        for k in ("title", "caption", "status", "platform", "permalink"):
            if k in payload:
                setattr(p, k, payload[k])
        if "hashtags" in payload:
            p.hashtags = payload["hashtags"] or []
        if payload.get("scheduled_at"):
            p.scheduled_at = social_publish._iso_to_naive_utc(payload["scheduled_at"])
            p.status = "scheduled"
        if "meta" in payload:
            p.meta = {**(p.meta or {}), **(payload["meta"] or {})}
        p.updated_at = datetime.utcnow()
        s.add(p)
        s.flush()
        s.refresh(p)
        return _dump(p)


@router.post("/social/posts/{pid}/publish")
def publish_now(pid: int):
    jid = manager.submit(JobType.PUBLISH, title=f"Publish post {pid}",
                         params={"post_ids": [pid]})
    return {"job_id": jid}


@router.post("/social/posts/{pid}/schedule")
def schedule(pid: int, payload: dict):
    return social_publish.schedule_post(pid, when_iso=payload.get("when_iso"))


@router.delete("/social/posts/{pid}")
def delete_post(pid: int):
    with session_scope() as s:
        p = s.get(SocialPost, pid)
        if p:
            s.delete(p)
    return {"deleted": pid}


# ── A/B testing ────────────────────────────────────────────────────────────
@router.post("/social/ab")
def create_ab(payload: dict):
    if not payload.get("clip_id"):
        raise HTTPException(400, "clip_id required")
    plats = payload.get("platforms") or settings.get("platforms_enabled", ["youtube"])
    return social_publish.create_ab_test(
        clip_id=payload["clip_id"], platforms=plats, variants=payload.get("variants"),
        base_title=payload.get("base_title", ""), base_caption=payload.get("base_caption", ""),
        hashtags=payload.get("hashtags", []), hooks=payload.get("hooks"),
        schedule=bool(payload.get("schedule", True)))


@router.get("/social/ab/{group}")
def ab_status(group: str):
    ev = social_publish.evaluate_ab(group)
    with session_scope() as s:
        posts = [_dump(p) for p in s.exec(
            select(SocialPost).where(SocialPost.variant_group == group)).all()]
    return {**ev, "posts": posts}


# ── best time ──────────────────────────────────────────────────────────────
@router.get("/social/besttime")
def best_time_summary():
    return besttime.summary()


@router.get("/social/besttime/{platform}")
def best_time_platform(platform: str):
    return {"platform": platform, "slots": besttime.upcoming(platform)}


# ── metrics / analytics ────────────────────────────────────────────────────
@router.post("/social/metrics/sync")
def metrics_sync():
    jid = manager.submit(JobType.SOCIAL_METRICS, title="Sync social metrics", params={})
    return {"job_id": jid}


@router.get("/social/metrics")
def metrics_summary():
    with session_scope() as s:
        posts = [_dump(p) for p in s.exec(select(SocialPost)).all()]
        latest = {}
        for p in posts:
            row = s.exec(select(SocialMetric).where(SocialMetric.post_id == p["id"])
                         .order_by(SocialMetric.ts.desc())).first()
            if row:
                latest[p["id"]] = _dump(row)
    agg = {}
    for p in posts:
        m = latest.get(p["id"])
        if not m:
            continue
        a = agg.setdefault(p["platform"], {"posts": 0, "views": 0, "likes": 0,
                                           "comments": 0, "shares": 0})
        a["posts"] += 1
        for k in ("views", "likes", "comments", "shares"):
            a[k] += int(m.get(k, 0) or 0)
    return {"platforms": agg, "latest": latest,
            "posts": [p for p in posts
                      if p["status"] in ("published", "scheduled", "manual_ready", "publishing")]}


@router.get("/social/calendar")
def calendar():
    with session_scope() as s:
        rows = s.exec(select(SocialPost).where(
            SocialPost.status.in_(["scheduled", "published"]))).all()
        return [{"id": p.id, "platform": p.platform, "title": p.title, "status": p.status,
                 "scheduled_at": p.scheduled_at.isoformat() if p.scheduled_at else None,
                 "published_at": p.published_at.isoformat() if p.published_at else None,
                 "variant_group": p.variant_group} for p in rows]
