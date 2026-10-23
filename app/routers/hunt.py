"""Clip Hunter API — themes on a schedule, the clips they find, and what to do
with them (download, remix, post, compile into a long-form video)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from sqlmodel import select

from ..config import FOUND_DIR, settings
from ..db import session_scope
from ..jobs import manager
from ..models import FoundClip, Hunt, JobType

router = APIRouter(prefix="/api")


def _dump(o):
    return o.model_dump() if hasattr(o, "model_dump") else dict(o)


def _resync() -> None:
    try:
        from ..services.scheduler import sync_hunts
        sync_hunts()
    except Exception:  # noqa: BLE001
        pass


# ── hunts ──────────────────────────────────────────────────────────────────
@router.get("/hunts")
def list_hunts():
    from ..services.scheduler import next_hunt_runs
    nxt = next_hunt_runs()
    with session_scope() as s:
        rows = s.exec(select(Hunt).order_by(Hunt.id.desc())).all()
        out = []
        for h in rows:
            d = _dump(h)
            d["next_run"] = nxt.get(h.id)
            d["counts"] = {st: 0 for st in ("found", "ready", "remixed", "posted")}
            out.append(d)
        for f in s.exec(select(FoundClip)).all():
            for d in out:
                if d["id"] == f.hunt_id and f.status in d["counts"]:
                    d["counts"][f.status] += 1
    return out


@router.get("/hunts/themes")
def hunt_themes():
    """Starter themes the hunter already knows how to research."""
    from ..services.hunter import ALL_SOURCES, THEME_SEEDS
    return {"themes": list(THEME_SEEDS.keys()), "sources": ALL_SOURCES,
            "twitch_key": bool(settings.key("twitch") and settings.key("twitch_secret"))}


def _apply(h: Hunt, payload: dict) -> None:
    for k in ("name", "theme"):
        if k in payload:
            setattr(h, k, str(payload[k] or "").strip())
    if "keywords" in payload:
        kw = payload["keywords"]
        if isinstance(kw, str):
            kw = [x.strip() for x in kw.replace("\n", ",").split(",")]
        h.keywords = [x for x in kw if x]
    for k in ("sources",):
        if k in payload:
            h.sources = [x for x in (payload[k] or []) if x]
    if "channel_id" in payload:
        h.channel_id = payload["channel_id"] or None
    if "enabled" in payload:
        h.enabled = bool(payload["enabled"])
    for k in ("schedule", "filters", "actions"):
        if k in payload and isinstance(payload[k], dict):
            setattr(h, k, {**(getattr(h, k) or {}), **payload[k]})
    if not h.name:
        h.name = h.theme
    h.updated_at = datetime.utcnow()


@router.post("/hunts")
def create_hunt(payload: dict):
    if not (payload.get("theme") or "").strip():
        raise HTTPException(400, "give the hunt a theme (e.g. streamers, celebrities)")
    with session_scope() as s:
        h = Hunt(schedule={"times": ["09:00"], "days": []},
                 filters={"window": "today", "max_age_hours": 72, "limit": 30},
                 actions={"download": 6, "remix": False, "post": False, "longform": False,
                          "platforms": ["youtube", "tiktok", "instagram", "facebook"]},
                 sources=list(settings.get("hunt_sources") or ["youtube", "twitch", "kick", "news"]))
        _apply(h, payload)
        s.add(h)
        s.flush()
        s.refresh(h)
        out = _dump(h)
    _resync()
    return out


@router.patch("/hunts/{hid}")
def update_hunt(hid: int, payload: dict):
    with session_scope() as s:
        h = s.get(Hunt, hid)
        if not h:
            raise HTTPException(404, "hunt not found")
        _apply(h, payload)
        s.add(h)
        s.flush()
        s.refresh(h)
        out = _dump(h)
    _resync()
    return out


@router.delete("/hunts/{hid}")
def delete_hunt(hid: int):
    with session_scope() as s:
        h = s.get(Hunt, hid)
        if not h:
            raise HTTPException(404, "hunt not found")
        for f in s.exec(select(FoundClip).where(FoundClip.hunt_id == hid)).all():
            f.hunt_id = None
            s.add(f)
        s.delete(h)
    _resync()
    return {"deleted": hid}


@router.post("/hunts/{hid}/run")
def run_hunt_now(hid: int):
    with session_scope() as s:
        h = s.get(Hunt, hid)
        if not h:
            raise HTTPException(404, "hunt not found")
        title, cid = f"Hunt: {h.name or h.theme}", h.channel_id
    jid = manager.submit(JobType.HUNT, title=title, channel_id=cid, params={"hunt_id": hid})
    return {"job_id": jid}


@router.post("/hunts/quick")
def quick_hunt(payload: dict):
    """One-off research for a theme, without saving a schedule."""
    theme = (payload.get("theme") or "").strip()
    if not theme:
        raise HTTPException(400, "theme required")
    jid = manager.submit(JobType.HUNT, title=f"Quick hunt: {theme}",
                         params={"theme": theme, "keywords": payload.get("keywords") or [],
                                 "sources": payload.get("sources") or [],
                                 "filters": payload.get("filters") or {}, "actions": payload.get("actions") or {}})
    return {"job_id": jid}


# ── found clips ────────────────────────────────────────────────────────────
@router.get("/found")
def list_found(hunt_id: int | None = None, status: str | None = None, limit: int = 120):
    with session_scope() as s:
        q = select(FoundClip).order_by(FoundClip.created_at.desc(), FoundClip.score.desc())
        rows = s.exec(q).all()
        out = []
        for f in rows:
            if hunt_id and f.hunt_id != hunt_id:
                continue
            if status and f.status != status:
                continue
            if not status and f.status == "rejected":
                continue
            d = _dump(f)
            d["has_file"] = bool(f.local_path and Path(f.local_path).exists())
            out.append(d)
            if len(out) >= limit:
                break
    return out


@router.get("/found/{fid}/file")
def found_file(fid: int):
    with session_scope() as s:
        f = s.get(FoundClip, fid)
        if not f or not f.local_path or not Path(f.local_path).exists():
            raise HTTPException(404, "not downloaded yet")
        p = Path(f.local_path)
    try:
        p.resolve().relative_to(FOUND_DIR.resolve())
    except ValueError:
        raise HTTPException(403, "outside the found-clips folder")
    return FileResponse(p, media_type="video/mp4")


@router.post("/found/{fid}/download")
def found_download(fid: int):
    from ..services import hunter
    try:
        got = hunter.download_found(fid, max_duration=float(settings.get("hunt_max_duration", 180)) * 2)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, str(e)[:300])
    return {"ok": True, "path": got["path"]}


@router.post("/found/{fid}/reject")
def found_reject(fid: int):
    with session_scope() as s:
        f = s.get(FoundClip, fid)
        if not f:
            raise HTTPException(404, "not found")
        f.status = "rejected"
        f.updated_at = datetime.utcnow()
        s.add(f)
    return {"ok": True}


@router.post("/found/remix")
def found_remix(payload: dict):
    """Remix found clips into shorts: {found_ids, voiceover: auto|intro|commentary|none,
    platforms, post}."""
    ids = [int(x) for x in (payload.get("found_ids") or []) if x]
    if not ids:
        raise HTTPException(400, "pick at least one clip")
    jid = manager.submit(JobType.REMIX, title=f"Remix {len(ids)} clip(s)",
                         params={"found_ids": ids, "voiceover": payload.get("voiceover", "auto"),
                                 "platforms": payload.get("platforms"), "post": bool(payload.get("post"))})
    return {"job_id": jid}


@router.post("/compile")
def compile_longform(payload: dict):
    """The long-form agent: {found_ids | clip_ids, theme, channel_id, title}."""
    found_ids = [int(x) for x in (payload.get("found_ids") or []) if x]
    clip_ids = [int(x) for x in (payload.get("clip_ids") or []) if x]
    if len(found_ids) + len(clip_ids) < 2:
        raise HTTPException(400, "pick at least 2 clips for a long-form video")
    jid = manager.submit(JobType.COMPILE, title=f"Long-form: {payload.get('theme') or 'compilation'}",
                         channel_id=payload.get("channel_id"),
                         params={"found_ids": found_ids, "clip_ids": clip_ids,
                                 "theme": payload.get("theme") or "", "title": payload.get("title") or "",
                                 "channel_id": payload.get("channel_id")})
    return {"job_id": jid}
