"""Live clipper API — channels to watch, their live signal, and the moments cut."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, HTTPException
from sqlmodel import select

from ..db import session_scope
from ..models import Clip, LiveWatch

router = APIRouter(prefix="/api")


def _dump(o):
    return o.model_dump() if hasattr(o, "model_dump") else dict(o)


@router.get("/live")
def list_watches():
    from ..services.live import manager
    with session_scope() as s:
        rows = s.exec(select(LiveWatch).order_by(LiveWatch.id.desc())).all()
        out = [{**_dump(w), "runtime": manager.runtime(w.id)} for w in rows]
    return out


@router.post("/live")
def add_watch(payload: dict):
    from ..services import live
    try:
        platform, channel, url = live.parse_channel(payload.get("channel") or payload.get("url") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))
    with session_scope() as s:
        dup = s.exec(select(LiveWatch).where(LiveWatch.platform == platform,
                                             LiveWatch.channel == channel)).first()
        if dup:
            raise HTTPException(409, f"{channel} is already on the watch list")
        w = LiveWatch(platform=platform, channel=channel, url=url, name=payload.get("name") or channel,
                      enabled=bool(payload.get("enabled", True)), settings=payload.get("settings") or {})
        s.add(w)
        s.flush()
        s.refresh(w)
        out = _dump(w)
    if out["enabled"]:
        live.manager.ensure(out["id"])
    return out


@router.patch("/live/{wid}")
def update_watch(wid: int, payload: dict):
    from ..services import live
    with session_scope() as s:
        w = s.get(LiveWatch, wid)
        if not w:
            raise HTTPException(404, "not on the watch list")
        if "enabled" in payload:
            w.enabled = bool(payload["enabled"])
        if "name" in payload:
            w.name = str(payload["name"] or w.channel)
        if isinstance(payload.get("settings"), dict):
            w.settings = {**(w.settings or {}), **payload["settings"]}
        w.updated_at = datetime.utcnow()
        s.add(w)
        s.flush()
        s.refresh(w)
        out = _dump(w)
    if out["enabled"]:
        live.manager.ensure(wid)
    else:
        live.manager.stop(wid)
    return out


@router.delete("/live/{wid}")
def delete_watch(wid: int):
    from ..services import live
    live.manager.stop(wid)
    with session_scope() as s:
        w = s.get(LiveWatch, wid)
        if not w:
            raise HTTPException(404, "not on the watch list")
        s.delete(w)
    return {"deleted": wid}


@router.post("/live/{wid}/clip")
def clip_now(wid: int, payload: dict | None = None):
    """'Clip that!' — cut the last N seconds of a watched stream right now."""
    from ..services import live
    seconds = float((payload or {}).get("seconds") or 45)
    try:
        res = live.manager.clip_now(wid, seconds=max(10.0, min(120.0, seconds)))
    except ValueError as e:
        raise HTTPException(409, str(e))
    if not res:
        raise HTTPException(409, "nothing buffered yet — the stream may be offline or in an ad break")
    return res


@router.get("/live/{wid}/moments")
def moments(wid: int, limit: int = 30):
    with session_scope() as s:
        rows = s.exec(select(Clip).where(Clip.origin == "live").order_by(Clip.id.desc())).all()
        out = [_dump(c) for c in rows if ((c.meta or {}).get("live") or {}).get("watch_id") == wid][:limit]
    return out
