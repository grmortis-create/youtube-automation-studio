"""Studio API — the endpoints that turn the pipeline into a workbench.

The original API could only *start* a black-box run: submit a topic, wait, get a
finished file. Everything a creator actually does between those two moments —
read the script, rewrite the hook, swap one bad image, try three titles, redo the
thumbnail — had no endpoint at all.

This router adds that missing half:

  * read a video as a **workbench** (scenes joined to their images + audio)
  * edit the title / description / tags / script in place
  * run **one stage** or run **up to a stage** and pause for review
  * regenerate a single scene image, or the thumbnail, on demand
  * ask the LLM for titles, hooks, descriptions, tags and topic ideas
  * serve any managed media file safely

Everything writes through the same models the pipeline uses, so an edit made here
is picked up by the next stage without a special case.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlmodel import select

from ..config import DATA_DIR, settings
from ..db import session_scope
from ..events import bus
from ..jobs import manager
from ..models import Asset, Channel, JobType, Script, Video, VideoStatus

log = logging.getLogger("studio.api")
router = APIRouter(prefix="/api")

# The ordered stage names the UI shows as a build bar.
STAGE_ORDER = ["script", "voice", "assets", "assemble", "thumbnail", "shorts", "upload"]
SONG_STAGE_ORDER = ["script", "song", "assets", "assemble", "thumbnail", "upload"]


# ── helpers ───────────────────────────────────────────────────────────────
def _media_url(path: str | None) -> str | None:
    """A path on disk becomes a URL the browser can load, or None when absent."""
    if not path:
        return None
    p = Path(path)
    if not p.exists():
        return None
    try:
        rel = p.resolve().relative_to(DATA_DIR.resolve())
    except ValueError:
        return None
    return "/api/media/" + str(rel).replace("\\", "/")


def _stage_state(v: Video, script: Script | None, assets: list[Asset]) -> list[dict]:
    """What is done, what is next — the build bar's data.

    Asset rows are written best-effort by the stages, so the files on disk are the
    honest answer: a build bar that says "voice: not yet" over a folder full of
    narration would send the user to redo work that is already done.
    """
    from ..config import ASSETS_DIR, VOICES_DIR
    order = SONG_STAGE_ORDER if (v.meta or {}).get("is_song") else STAGE_ORDER
    if v.fmt == "short":
        order = [n for n in order if n != "shorts"]
    vdir, adir = VOICES_DIR / f"video_{v.id}", ASSETS_DIR / f"video_{v.id}"
    has_audio = (any(a.kind == "audio" for a in assets)
                 or (vdir.is_dir() and any(vdir.iterdir())))
    has_images = (any(a.kind in ("image", "clip") for a in assets)
                  or (adir.is_dir() and any(adir.iterdir())))
    # A short-format video has no video_path: the assemble stage writes its single
    # 9:16 render straight to short_path. Reading only video_path therefore marked a
    # finished Short as "not assembled", and offered to redo work already done.
    rendered = v.short_path if v.fmt == "short" else v.video_path
    done = {
        "script": bool(script and script.sections),
        "voice": has_audio,
        "song": has_audio,
        "assets": has_images,
        "assemble": bool(rendered and Path(rendered).exists()),
        "thumbnail": bool(v.thumbnail_path and Path(v.thumbnail_path).exists()),
        # Deriving Shorts only applies to a long video; a Short IS the short.
        "shorts": (v.fmt == "short") or bool(v.short_path and Path(v.short_path).exists()),
        "upload": bool(v.youtube_video_id),
    }
    out = []
    for name in order:
        out.append({"name": name, "done": bool(done.get(name)),
                    "optional": name in ("shorts", "upload")})
    return out


def _scenes(vid: int, script: Script | None, assets: list[Asset]) -> list[dict]:
    """Join the written sections to the media each one produced."""
    if not script or not script.sections:
        return []
    by_section: dict[int, list[Asset]] = {}
    for a in assets:
        if a.kind not in ("image", "clip"):
            continue
        idx = (a.meta or {}).get("section")
        if isinstance(idx, int):
            by_section.setdefault(idx, []).append(a)

    from ..config import VOICES_DIR
    vdir = VOICES_DIR / f"video_{vid}"

    out = []
    for i, sec in enumerate(script.sections):
        media = []
        for a in sorted(by_section.get(i, []), key=lambda x: x.id or 0):
            url = _media_url(a.path)
            if url:
                media.append({"id": a.id, "kind": a.kind, "url": url,
                              "prompt": a.prompt, "provider": a.provider})
        audio = None
        for cand in (vdir / f"sec_{i:03d}_t.m4a", vdir / f"sec_{i:03d}.mp3",
                     vdir / f"line_{i:03d}.mp3"):
            if cand.exists():
                audio = _media_url(str(cand))
                break
        out.append({
            "index": i,
            "heading": sec.get("heading", "") or f"Scene {i + 1}",
            "narration": sec.get("narration", ""),
            "visual_prompt": sec.get("visual_prompt", ""),
            "broll_keywords": sec.get("broll_keywords") or [],
            "seconds": float(sec.get("seconds") or 0),
            "media": media,
            "audio": audio,
        })
    return out


def _load(vid: int) -> tuple[Video, Optional[Script], list[Asset], Optional[Channel]]:
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        assets = list(s.exec(select(Asset).where(Asset.video_id == vid)).all())
        ch = s.get(Channel, v.channel_id) if v.channel_id else None
        for obj in [v, script, ch, *assets]:
            if obj is not None:
                s.expunge(obj)
    return v, script, assets, ch


# ── the workbench view ────────────────────────────────────────────────────
@router.get("/studio/{vid}")
def workbench(vid: int):
    """Everything one video editor screen needs, in a single round trip."""
    v, script, assets, ch = _load(vid)
    return {
        "video": {
            "id": v.id, "title": v.title, "topic": v.topic, "hook": v.hook,
            "description": v.description, "tags": v.tags, "fmt": v.fmt,
            "status": v.status, "privacy": v.privacy, "approved": v.approved,
            "duration_sec": v.duration_sec, "channel_id": v.channel_id,
            "youtube_video_id": v.youtube_video_id, "meta": v.meta,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        },
        "channel": ({"id": ch.id, "name": ch.name, "niche": ch.niche, "kind": ch.kind,
                     "persona": ch.persona, "visual_style": ch.visual_style,
                     "default_voice": ch.default_voice} if ch else None),
        "media": {
            "video": _media_url(v.video_path),
            "short": _media_url(v.short_path),
            "thumbnail": _media_url(v.thumbnail_path),
        },
        "script": ({"id": script.id, "hook": script.hook,
                    "title_options": script.title_options,
                    "description": script.description, "tags": script.tags,
                    "hashtags": script.hashtags, "cta": script.cta,
                    "word_count": script.word_count, "model_used": script.model_used}
                   if script else None),
        "scenes": _scenes(vid, script, assets),
        "stages": _stage_state(v, script, assets),
    }


# ── editing ───────────────────────────────────────────────────────────────
class VideoPatch(BaseModel):
    title: Optional[str] = None
    topic: Optional[str] = None
    hook: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[list[str]] = None
    privacy: Optional[str] = None
    fmt: Optional[str] = None
    channel_id: Optional[int] = None
    meta: Optional[dict[str, Any]] = None


@router.patch("/studio/{vid}")
def patch_video(vid: int, body: VideoPatch):
    """Edit the packaging of a video. Only the fields you send change."""
    from datetime import datetime
    fields = body.model_dump(exclude_none=True)
    if not fields:
        return {"ok": True, "changed": []}
    meta_patch = fields.pop("meta", None)
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        for k, val in fields.items():
            setattr(v, k, val)
        if meta_patch:
            v.meta = {**(v.meta or {}), **meta_patch}
        v.updated_at = datetime.utcnow()
        s.add(v)
    bus.entity_update("video", {"id": vid, **fields})
    return {"ok": True, "changed": sorted([*fields, *(["meta"] if meta_patch else [])])}


class ScenePatch(BaseModel):
    heading: Optional[str] = None
    narration: Optional[str] = None
    visual_prompt: Optional[str] = None
    broll_keywords: Optional[list[str]] = None
    seconds: Optional[float] = None


@router.patch("/studio/{vid}/scenes/{index}")
def patch_scene(vid: int, index: int, body: ScenePatch):
    """Rewrite one scene. The next voice/assets run picks the new text up."""
    fields = body.model_dump(exclude_none=True)
    with session_scope() as s:
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if not script:
            raise HTTPException(404, "this video has no script yet")
        secs = [dict(x) for x in (script.sections or [])]
        if not 0 <= index < len(secs):
            raise HTTPException(404, f"scene {index} does not exist")
        secs[index].update(fields)
        script.sections = secs
        script.full_narration = "\n\n".join(x.get("narration", "") for x in secs)
        script.word_count = len(script.full_narration.split())
        s.add(script)
    bus.entity_update("video", {"id": vid, "scene": index})
    return {"ok": True, "scene": index, "changed": sorted(fields)}


class SceneInsert(BaseModel):
    at: Optional[int] = None                 # None = append
    heading: str = "New scene"
    narration: str = ""
    visual_prompt: str = ""
    seconds: float = 8.0


@router.post("/studio/{vid}/scenes")
def add_scene(vid: int, body: SceneInsert):
    with session_scope() as s:
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if not script:
            raise HTTPException(404, "this video has no script yet")
        secs = [dict(x) for x in (script.sections or [])]
        new = {"heading": body.heading, "narration": body.narration,
               "visual_prompt": body.visual_prompt, "broll_keywords": [],
               "seconds": body.seconds}
        at = len(secs) if body.at is None else max(0, min(int(body.at), len(secs)))
        secs.insert(at, new)
        script.sections = secs
        s.add(script)
    return {"ok": True, "index": at, "count": len(secs)}


@router.delete("/studio/{vid}/scenes/{index}")
def delete_scene(vid: int, index: int):
    with session_scope() as s:
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if not script:
            raise HTTPException(404, "this video has no script yet")
        secs = [dict(x) for x in (script.sections or [])]
        if not 0 <= index < len(secs):
            raise HTTPException(404, f"scene {index} does not exist")
        secs.pop(index)
        script.sections = secs
        s.add(script)
    return {"ok": True, "count": len(secs)}


# ── running stages ────────────────────────────────────────────────────────
class RunRequest(BaseModel):
    only: Optional[list[str]] = None         # run exactly these stages
    stop_after: Optional[str] = None         # run from the start up to this one
    resume: bool = False                     # skip stages already done
    publish: bool = False


@router.post("/studio/{vid}/run")
def run_stages(vid: int, body: RunRequest):
    """Drive the pipeline at whatever granularity the user asked for.

    No arguments runs the whole thing (the old one-click behaviour). `stop_after`
    pauses for review; `only` redoes a single step.
    """
    known = set(STAGE_ORDER) | set(SONG_STAGE_ORDER)
    for name in [*(body.only or []), *([body.stop_after] if body.stop_after else [])]:
        if name.lower() not in known:
            raise HTTPException(400, f"unknown stage '{name}' — "
                                     f"expected one of: {', '.join(STAGE_ORDER)}")
    with session_scope() as s:
        v = s.get(Video, vid)
        if not v:
            raise HTTPException(404, "video not found")
        cid, label = v.channel_id, (v.title or v.topic or f"video {vid}")
    what = (", ".join(body.only) if body.only
            else f"→ {body.stop_after}" if body.stop_after else "full build")
    jid = manager.submit(JobType.PIPELINE, title=f"{label} ({what})",
                         channel_id=cid, video_id=vid,
                         params={"only": body.only, "stop_after": body.stop_after,
                                 "resume": body.resume, "publish": body.publish})
    return {"job_id": jid, "video_id": vid, "running": what}


class SceneImageRequest(BaseModel):
    prompt: Optional[str] = None             # None = reuse the scene's visual_prompt
    replace: bool = True                     # drop the scene's existing images first


@router.post("/studio/{vid}/scenes/{index}/image")
def regenerate_scene_image(vid: int, index: int, body: SceneImageRequest):
    """Redo one picture without re-running the whole illustration stage."""
    if body.prompt:
        with session_scope() as s:
            script = s.exec(select(Script).where(Script.video_id == vid)
                            .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
            if not script:
                raise HTTPException(404, "this video has no script yet")
            secs = [dict(x) for x in (script.sections or [])]
            if not 0 <= index < len(secs):
                raise HTTPException(404, f"scene {index} does not exist")
            secs[index]["visual_prompt"] = body.prompt
            script.sections = secs
            s.add(script)
    jid = manager.submit(JobType.SCENE_IMAGE, title=f"Scene {index + 1} image",
                         video_id=vid, params={"index": index, "replace": body.replace})
    return {"job_id": jid}


class ThumbRequest(BaseModel):
    text: Optional[str] = None               # the 0-3 words burned onto the image
    prompt: Optional[str] = None             # what the background should show


@router.post("/studio/{vid}/thumbnail")
def regenerate_thumbnail(vid: int, body: ThumbRequest):
    patch: dict[str, Any] = {}
    if body.text is not None:
        patch["thumbnail_text"] = body.text
    if body.prompt is not None:
        patch["thumbnail_prompt"] = body.prompt
    if patch:
        with session_scope() as s:
            v = s.get(Video, vid)
            if not v:
                raise HTTPException(404, "video not found")
            v.meta = {**(v.meta or {}), **patch}
            s.add(v)
    with session_scope() as s:
        v = s.get(Video, vid)
        cid = v.channel_id if v else None
    jid = manager.submit(JobType.PIPELINE, title=f"Thumbnail for video {vid}",
                         channel_id=cid, video_id=vid, params={"only": ["thumbnail"]})
    return {"job_id": jid}


# ── media serving ─────────────────────────────────────────────────────────
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4",
         ".webm": "video/webm", ".mp3": "audio/mpeg", ".m4a": "audio/mp4",
         ".wav": "audio/wav", ".srt": "text/plain", ".vtt": "text/vtt",
         ".json": "application/json"}


@router.get("/media/{path:path}")
def media(path: str):
    """Serve a file from the studio's data directory.

    Resolves the real path and confirms it stays inside DATA_DIR, so a crafted
    `../../` cannot read anything else on the machine.
    """
    target = (DATA_DIR / path).resolve()
    try:
        target.relative_to(DATA_DIR.resolve())
    except ValueError:
        raise HTTPException(403, "outside the data directory")
    if not target.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(target, media_type=_MIME.get(target.suffix.lower(),
                                                     "application/octet-stream"))


# ── AI assistance ─────────────────────────────────────────────────────────
class RewriteRequest(BaseModel):
    text: str
    instruction: str = "Make it sharper and more concrete."
    video_id: Optional[int] = None


class IdeaRequest(BaseModel):
    channel_id: int
    n: int = 8
    brief: str = ""


def _assist(fn, *a, **kw):
    """Run an AI helper and turn its failure into a readable message, not a 500."""
    from ..services import ai_assist
    try:
        return fn(*a, **kw)
    except ai_assist.AssistError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        log.warning("ai assist failed: %s", e)
        raise HTTPException(502, f"the AI backend failed: {e}")


@router.get("/ai/status")
def ai_status():
    """Which model is actually answering — so a degraded studio says so out loud."""
    from ..services import ai_assist
    return ai_assist.provider_status()


@router.post("/ai/titles/{vid}")
def ai_titles(vid: int, n: int = Query(6, ge=1, le=12)):
    from ..services import ai_assist
    return {"titles": _assist(ai_assist.titles, vid, n)}


@router.post("/ai/hooks/{vid}")
def ai_hooks(vid: int, n: int = Query(4, ge=1, le=8)):
    from ..services import ai_assist
    return {"hooks": _assist(ai_assist.hooks, vid, n)}


@router.post("/ai/description/{vid}")
def ai_description(vid: int):
    from ..services import ai_assist
    return _assist(ai_assist.description, vid)


@router.post("/ai/tags/{vid}")
def ai_tags(vid: int):
    from ..services import ai_assist
    return _assist(ai_assist.tags, vid)


@router.post("/ai/thumbnail-ideas/{vid}")
def ai_thumbnail_ideas(vid: int):
    from ..services import ai_assist
    return {"ideas": _assist(ai_assist.thumbnail_ideas, vid)}


@router.post("/ai/visual-prompts/{vid}")
def ai_visual_prompts(vid: int, apply: bool = Query(False)):
    """Rewrite every scene's image prompt as one coherent look; optionally save them."""
    from ..services import ai_assist
    prompts = _assist(ai_assist.visual_prompts, vid)
    if apply:
        with session_scope() as s:
            script = s.exec(select(Script).where(Script.video_id == vid)
                            .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
            if script:
                secs = [dict(x) for x in (script.sections or [])]
                for p in prompts:
                    i = p["index"]
                    if 0 <= i < len(secs):
                        secs[i]["visual_prompt"] = p["visual_prompt"]
                script.sections = secs
                s.add(script)
    return {"prompts": prompts, "applied": apply}


@router.post("/ai/ideas")
def ai_ideas(body: IdeaRequest):
    from ..services import ai_assist
    return {"ideas": _assist(ai_assist.ideas, body.channel_id, body.n, body.brief)}


@router.post("/ai/rewrite")
def ai_rewrite(body: RewriteRequest):
    from ..services import ai_assist
    return {"text": _assist(ai_assist.rewrite, body.text, body.instruction,
                            context_vid=body.video_id)}


# ── co-pilot ──────────────────────────────────────────────────────────────
class ChatRequest(BaseModel):
    message: str
    chat_id: Optional[str] = None


@router.post("/copilot/chat")
def copilot_chat(body: ChatRequest):
    """Send the co-pilot a message. Returns a job id; the reply streams over /ws."""
    from ..services import copilot
    msg = (body.message or "").strip()
    if not msg:
        raise HTTPException(400, "say something first")
    chat_id = body.chat_id or copilot.new_chat_id()
    jid = manager.submit(JobType.COPILOT, title=f"Copilot: {msg[:50]}",
                         params={"message": msg, "chat_id": chat_id})
    return {"job_id": jid, "chat_id": chat_id}


@router.get("/copilot/history")
def copilot_history(chat_id: str = Query("default")):
    from ..services import copilot
    return {"chat_id": chat_id, "messages": copilot.load_chat(chat_id)}


@router.delete("/copilot/history")
def copilot_clear(chat_id: str = Query("default")):
    from ..services import copilot
    copilot.save_chat(chat_id, [])
    return {"ok": True}


# ── local video generation (MiniMax H3) ───────────────────────────────────
@router.get("/video-models")
def video_models():
    """What can turn a still into moving footage, and whether each one is ready.

    The local model is reported separately from the hosted ones because its
    failure modes are different: no key to be missing, but a ComfyUI that has to
    be running, weights that have to be on disk, and a GPU that has to fit it.
    """
    from ..providers import ai_video
    from ..services import comfy_h3

    hosted = []
    for name, rate in (("fal", 0.07), ("replicate", 0.05), ("runway", 0.05)):
        hosted.append({"name": name, "local": False,
                       "ready": bool(settings.key(name)),
                       "reason": "" if settings.key(name) else f"{name} API key not set",
                       "cost_per_second": rate})
    return {
        "enabled": bool(settings.get("ai_video_enabled", True)),
        "priority": ai_video._priority(),
        "providers": hosted + [comfy_h3.status()],
    }


class H3Toggle(BaseModel):
    enabled: bool
    prefer: bool = False          # also move it to the front of the priority list


@router.post("/video-models/h3")
def set_h3(body: H3Toggle):
    """Switch the local model on or off, and optionally prefer it over the cloud."""
    from ..providers import ai_video
    values: dict[str, Any] = {"h3_enabled": bool(body.enabled)}
    if body.enabled and body.prefer:
        pri = [n for n in ai_video._priority() if n != "minimax_h3"]
        values["ai_video_priority"] = ["minimax_h3", *pri]
    elif not body.enabled:
        values["ai_video_priority"] = [n for n in ai_video._priority()
                                       if n != "minimax_h3"] + ["minimax_h3"]
    settings.save_file(values)
    settings.reload()
    from ..services import comfy_h3
    return {"ok": True, **comfy_h3.status()}


@router.get("/video-models/h3/check")
def check_h3():
    """Probe the local model end to end without generating anything."""
    from ..services import comfy_h3
    ok, reason = comfy_h3.reachable()
    return {"ready": ok, "reason": reason, **comfy_h3.status()}
