"""Clip Studio API — auto-cut, manual timeline edits, render, import/upload.

The Clip Studio front-end drives these endpoints:
  * pick a source (studio video OR an imported Google-Flow / uploaded file)
  * auto-cut → the engine proposes scored clips (as a job)
  * manually nudge each clip's in/out points (PATCH) — captions re-sync
  * render (job) → 9:16 / 1:1 / 16:9 with burned karaoke captions
  * preview / download the rendered file, or send it to the Publish queue
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlmodel import select

from ..config import CLIPS_DIR, DATA_DIR, UPLOADS_DIR, settings
from ..db import session_scope
from ..jobs import manager
from ..models import Clip, JobType, Video
from ..services import clipper, ffmpeg

router = APIRouter(prefix="/api")

_VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


def _dump(o):
    return o.model_dump() if hasattr(o, "model_dump") else dict(o)


# ── list + sources ─────────────────────────────────────────────────────────
@router.get("/clips")
def list_clips(video_id: int | None = None, status: str | None = None, limit: int = 200):
    with session_scope() as s:
        rows = s.exec(select(Clip).order_by(Clip.id.desc())).all()
        out = []
        for c in rows:
            if video_id and c.source_video_id != video_id:
                continue
            if status and c.status != status:
                continue
            out.append(_dump(c))
            if len(out) >= limit:
                break
    return out


@router.get("/clips/sources")
def clip_sources():
    """Everything you can cut FROM: rendered studio videos + imported files."""
    srcs = []
    with session_scope() as s:
        vids = s.exec(select(Video).where(Video.video_path.is_not(None))
                      .order_by(Video.id.desc())).all()
        for v in vids:
            if v.video_path and Path(v.video_path).exists():
                srcs.append({"kind": "studio", "video_id": v.id,
                             "title": v.title or v.topic or f"Video {v.id}",
                             "source_path": v.video_path,
                             "duration": round(v.duration_sec or 0, 1),
                             "channel_id": v.channel_id})
    for p in sorted(UPLOADS_DIR.glob("*")):
        if p.suffix.lower() in _VIDEO_EXT and p.is_file():
            srcs.append({"kind": "import", "video_id": None, "title": p.stem,
                         "source_path": str(p),
                         "duration": round(ffmpeg.media_duration(str(p)), 1)})
    return srcs


@router.get("/clips/source-file")
def source_file(video_id: int | None = None, path: str | None = None):
    """Stream a SOURCE video (studio render or imported file) for the editor's
    scrubber. Imported paths must live under the uploads dir (no arbitrary reads)."""
    target = None
    if video_id:
        with session_scope() as s:
            v = s.get(Video, video_id)
            target = v.video_path if v else None
    elif path:
        p = Path(path)
        try:
            inside = str(p.resolve()).startswith(str(UPLOADS_DIR.resolve()))
        except Exception:
            inside = False
        if inside and p.exists():
            target = str(p)
    if not target or not Path(target).exists():
        raise HTTPException(404, "source not found")
    return FileResponse(target, media_type="video/mp4")


@router.post("/clips/upload")
async def upload_source(file: UploadFile = File(...)):
    """Upload an external video (e.g. a Google-Flow export) to cut clips from."""
    name = Path(file.filename or "upload.mp4").name
    dest = UPLOADS_DIR / name
    dest.write_bytes(await file.read())
    return {"source_path": str(dest), "title": dest.stem,
            "duration": round(ffmpeg.media_duration(str(dest)), 1), "kind": "import"}


@router.get("/clips/engine")
def engine_status():
    """Is the smart engine ready, and what can the style pickers offer?"""
    from ..services import smartclip, transcribe
    ok, why = smartclip.available()
    return {"available": ok, "reason": why, "mode": settings.get("clip_engine", "smart"),
            "caption_presets": smartclip.caption_presets(), "layouts": smartclip.layout_styles(),
            "defaults": {"caption_preset": settings.get("clip_caption_preset", "pop"),
                         "layout": settings.get("clip_layout", "auto"),
                         "pacing": settings.get("clip_pacing", "tight"),
                         "title_card": settings.get("clip_title_card", True)},
            "whisper": transcribe.status()}


@router.post("/clips/fetch")
def fetch_url(payload: dict):
    """Paste a link (YouTube, Twitch/Kick VOD or clip, TikTok, X…): download it
    into the source library and, by default, let the AI cut the best clips."""
    url = (payload.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "paste a full video link (https://…)")
    params = {"action": "fetch", "url": url, "auto": bool(payload.get("auto", True))}
    for k in ("count", "ranges", "aspect", "layout", "pacing", "caption_preset", "title_card",
              "clip_request", "keyterms"):
        if payload.get(k) not in (None, ""):
            params[k] = payload[k]
    jid = manager.submit(JobType.CLIP, title=f"Clips from link", params=params)
    return {"job_id": jid}


@router.post("/clips/smart")
def smart_clips(payload: dict):
    """AI moments from a source already in the library (studio video or import)."""
    video_id = payload.get("video_id")
    source_path = payload.get("source_path")
    if not video_id and not source_path:
        raise HTTPException(400, "video_id or source_path required")
    params = {"action": "smart", "video_id": video_id, "source_path": source_path}
    for k in ("count", "ranges", "aspect", "layout", "pacing", "caption_preset", "title_card",
              "clip_request", "keyterms"):
        if payload.get(k) not in (None, ""):
            params[k] = payload[k]
    jid = manager.submit(JobType.CLIP, title="AI clips", params=params)
    return {"job_id": jid}


@router.post("/clips/{cid}/package")
def clip_package(cid: int, payload: dict | None = None):
    """Research + write titles, captions and tags for every platform."""
    from ..services import metadata, sources
    payload = payload or {}
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404, "clip not found")
        words, meta = list(c.words or []), dict(c.meta or {})
        src, origin = c.source_path, c.origin
    info = meta.get("source") or (sources.sidecar(src) if src else {})
    credit = meta.get("credit") or ""
    if not credit and info.get("creator") and origin in ("remix", "url", "live", "hunt"):
        credit = sources.credit_line(info).replace("🎥 ", "Credit: ")
    try:
        pkg = metadata.write_package(transcript_words=words, source=info,
                                     theme=payload.get("theme") or "", platforms=payload.get("platforms"),
                                     credit=credit, do_research=payload.get("research", True))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"the AI could not write the package: {e}")
    with session_scope() as s:
        c = s.get(Clip, cid)
        c.meta = {**(c.meta or {}), "package": pkg}
        if payload.get("apply", True):
            c.title = pkg["youtube"]["title"][:120]
            c.caption = (pkg.get("tiktok") or {}).get("caption") or pkg["youtube"]["description"]
            c.hashtags = pkg["youtube"]["hashtags"]
        c.updated_at = datetime.utcnow()
        s.add(c)
    return pkg


@router.post("/clips/{cid}/post")
def clip_post(cid: int, payload: dict):
    """Queue this clip on each platform with its researched words.
    when = "now" | "best" (each platform's next best slot) | ISO time."""
    from ..services import remix
    platforms = [p for p in (payload.get("platforms") or []) if p]
    if not platforms:
        raise HTTPException(400, "pick at least one platform")
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404, "clip not found")
        if c.status != "ready" or not c.out_path:
            raise HTTPException(409, "render the clip first")
    ids = remix.queue_posts(cid, platforms, when=payload.get("when") or "best")
    return {"post_ids": ids, "autopublish": bool(settings.get("social_autopublish", False))}


@router.get("/clips/{cid}/thumb")
def clip_thumb(cid: int):
    """A still from the rendered clip (cached next to it) for the grid."""
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c or not c.out_path or not Path(c.out_path).exists():
            raise HTTPException(404, "clip not rendered yet")
        path = Path(c.out_path)
    thumb = path.with_suffix(".jpg")
    if not thumb.exists():
        try:
            ffmpeg.run(["-ss", "1.0", "-i", str(path), "-frames:v", "1", "-vf", "scale=360:-2", str(thumb)])
        except Exception:  # noqa: BLE001
            raise HTTPException(404, "no thumbnail")
    return FileResponse(thumb, media_type="image/jpeg")


@router.post("/clips/suggest")
def suggest(payload: dict):
    """Auto-cut: analyse the source + propose scored clips (runs as a live job)."""
    video_id = payload.get("video_id")
    source_path = payload.get("source_path")
    if not video_id and not source_path:
        raise HTTPException(400, "video_id or source_path required")
    jid = manager.submit(JobType.CLIP, title="Auto-cut clips",
                         params={"action": "suggest", "video_id": video_id,
                                 "source_path": source_path, "count": payload.get("count"),
                                 "aspect": payload.get("aspect")})
    return {"job_id": jid}


@router.post("/clips/render")
def render_many(payload: dict):
    ids = payload.get("clip_ids") or []
    if not ids:
        raise HTTPException(400, "clip_ids required")
    jid = manager.submit(JobType.CLIP, title=f"Render {len(ids)} clip(s)",
                         params={"action": "render", "clip_ids": ids})
    return {"job_id": jid}


# ── single clip ────────────────────────────────────────────────────────────
@router.get("/clips/{cid}")
def get_clip(cid: int):
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404, "clip not found")
        return _dump(c)


@router.patch("/clips/{cid}")
def update_clip(cid: int, payload: dict):
    """Manual editor: move in/out points, edit title/caption/aspect/options.
    Changing the bounds re-syncs captions and marks the clip for re-render."""
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404, "clip not found")
        for k in ("title", "caption", "aspect"):
            if k in payload:
                setattr(c, k, payload[k])
        if "hashtags" in payload:
            c.hashtags = payload["hashtags"] or []
        if "options" in payload:
            c.options = {**(c.options or {}), **(payload["options"] or {})}
        if isinstance(payload.get("package"), dict):
            c.meta = {**(c.meta or {}), "package": payload["package"]}
        bounds_changed = False
        if "start_sec" in payload:
            c.start_sec = max(0.0, float(payload["start_sec"]))
            bounds_changed = True
        if "end_sec" in payload:
            c.end_sec = float(payload["end_sec"])
            bounds_changed = True
        if bounds_changed:
            if c.source_video_id:
                c.words = clipper.clip_words(c.source_video_id, c.start_sec, c.end_sec)
            c.out_path = None
            c.status = "draft"
        c.updated_at = datetime.utcnow()
        s.add(c)
        s.flush()
        s.refresh(c)
        return _dump(c)


@router.post("/clips/{cid}/render")
def render_one(cid: int):
    jid = manager.submit(JobType.CLIP, title=f"Render clip {cid}",
                         params={"action": "render", "clip_id": cid})
    return {"job_id": jid}


@router.get("/clips/{cid}/file")
def clip_file(cid: int):
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c or not c.out_path or not Path(c.out_path).exists():
            raise HTTPException(404, "clip not rendered yet")
        path = c.out_path
    return FileResponse(path, media_type="video/mp4", filename=Path(path).name)


@router.delete("/clips/{cid}")
def delete_clip(cid: int):
    import shutil
    with session_scope() as s:
        c = s.get(Clip, cid)
        if not c:
            raise HTTPException(404, "clip not found")
        s.delete(c)
    shutil.rmtree(CLIPS_DIR / f"clip_{cid}", ignore_errors=True)
    return {"deleted": cid}


# ── caption styles + brand kit ──────────────────────────────────────────────
@router.get("/caption-styles")
def caption_styles():
    from ..services import subtitles
    return subtitles.caption_style_list()


@router.get("/brandkit")
def get_brandkit():
    bk = dict(settings.get("brand_kit", {}) or {})
    bk["has_logo"] = bool(bk.get("logo_path") and Path(bk["logo_path"]).exists())
    return bk


@router.post("/brandkit")
def set_brandkit(payload: dict):
    bk = dict(settings.get("brand_kit", {}) or {})
    for k in ("caption_style", "caption_font", "brand_color", "caption_fill", "uppercase", "watermark"):
        if k in payload:
            bk[k] = payload[k]
    settings.save_file({"brand_kit": bk})
    settings.reload()
    return {"ok": True, "brand_kit": bk}


@router.post("/brandkit/logo")
async def brandkit_logo(file: UploadFile = File(...)):
    bdir = DATA_DIR / "brand"
    bdir.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "logo.png").suffix or ".png"
    dest = bdir / ("logo" + ext)
    dest.write_bytes(await file.read())
    bk = dict(settings.get("brand_kit", {}) or {})
    bk["logo_path"] = str(dest)
    bk.setdefault("watermark", True)
    settings.save_file({"brand_kit": bk})
    settings.reload()
    return {"ok": True, "has_logo": True}


@router.get("/brandkit/logo")
def brandkit_logo_file():
    bk = settings.get("brand_kit", {}) or {}
    lp = bk.get("logo_path")
    if not lp or not Path(lp).exists():
        raise HTTPException(404, "no logo")
    return FileResponse(lp)
