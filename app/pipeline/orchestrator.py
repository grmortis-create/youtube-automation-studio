"""Pipeline orchestrator — runs the ordered stages for one video, streaming
progress to the control panel and persisting state between stages.

Stage modules are imported lazily so a single missing/broken stage only fails
the pipeline run (with a clear message), never app boot.
"""
from __future__ import annotations

from datetime import datetime

from ..config import settings
from ..db import session_scope
from ..models import Video, VideoStatus
from .base import PipelineContext, Stage


def _build_stages(ctx: PipelineContext) -> list[Stage]:
    from .script import ScriptStage
    from .voice import VoiceStage
    from .assets import AssetsStage
    from .assemble import AssembleStage
    from .thumbnail import ThumbnailStage
    from .shorts import ShortsStage
    from .upload import UploadStage

    # Kids-song channels compose a SONG (SongStage) instead of narrating (VoiceStage);
    # every other stage is shared. Selected by Channel.kind.
    kind = getattr(ctx.channel, "kind", "") if ctx.channel else ""
    if kind == "kids_song":
        from .song import SongStage
        audio_stage: Stage = SongStage()
        # Kids "puppet" render mode: a 2.5D animated mascot sings the song (Tier-1
        # Kids Studio) — replaces the slideshow Assets+Assemble with one render stage.
        render_mode = ((ctx.channel.settings.get("render_mode") if ctx.channel else "")
                       or settings.get("kids_render_mode", "slideshow"))
        if render_mode == "puppet":
            from .puppet_stage import PuppetRenderStage
            return [ScriptStage(), audio_stage, PuppetRenderStage(), ThumbnailStage(), UploadStage()]
    else:
        audio_stage = VoiceStage()

    stages: list[Stage] = [ScriptStage(), audio_stage, AssetsStage(),
                           AssembleStage(), ThumbnailStage()]

    # Derive a vertical Short from a long video when requested.
    want_short = bool(ctx.video.meta.get("make_short",
                      ctx.channel.settings.get("auto_shorts", True) if ctx.channel else True))
    if ctx.video.fmt == "long" and want_short:
        stages.append(ShortsStage())

    # Upload last (the stage itself no-ops gracefully if not authorized / not requested).
    stages.append(UploadStage())
    return stages


# which stage outputs already exist for a given video status (for resume)
_STAGE_DONE_BY_STATUS = {
    "scripted": {"script"},
    "voiced": {"script", "voice", "song"},
    "assembled": {"script", "voice", "song", "assets", "assemble"},
    "ready": {"script", "voice", "song", "assets", "assemble", "thumbnail"},
}


def _reconstruct_sections(ctx: PipelineContext) -> list[dict]:
    """Rebuild the in-memory section contract from the saved Script row + the audio
    files already on disk, so a resume can skip script/voice and run the rest."""
    from pathlib import Path
    from sqlmodel import select
    from ..config import ASSETS_DIR, OUTPUTS_DIR, VOICES_DIR
    from ..models import Script
    from ..services import ffmpeg
    vid = ctx.video.id
    with session_scope() as s:
        row = s.exec(select(Script).where(Script.video_id == vid)
                     .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        secs = [dict(x) for x in (row.sections or [])] if row else []
    vdir = VOICES_DIR / f"video_{vid}"
    adir = ASSETS_DIR / f"video_{vid}"

    def _imgs_for(i: int) -> list[str]:
        # Reconnect the per-section images the AssetsStage wrote to disk
        # (sec_NN_*.png/.jpg) so resumed stages that need them — e.g. Shorts — are
        # not starved. Real photos first, then AI fills, placeholder last.
        cands = (list(adir.glob(f"sec_{i:02d}_*.png")) + list(adir.glob(f"sec_{i:02d}_*.jpg"))
                 + list(adir.glob(f"sec_{i:02d}_*.jpeg")))
        def _rank(p: Path) -> tuple[int, str]:
            n = p.name.lower()
            if "_ph" in n or "placeholder" in n:
                return (3, n)
            if "_ai" in n:
                return (2, n)
            if "real" in n:
                return (0, n)
            return (1, n)
        ordered, seen = [], set()
        for p in sorted(cands, key=_rank):
            sp = str(p)
            if sp not in seen and p.exists():
                seen.add(sp)
                ordered.append(sp)
        return ordered

    out: list[dict] = []
    for i, src in enumerate(secs):
        audio = None
        for cand in (vdir / f"sec_{i:03d}_t.m4a", vdir / f"sec_{i:03d}.mp3", vdir / f"line_{i:03d}.mp3"):
            if cand.exists():
                audio = str(cand)
                break
        dur = ffmpeg.media_duration(audio) if audio else (float(src.get("seconds", 0)) or 2.0)
        imgs = src.get("images") or _imgs_for(i)
        out.append({**src, "audio": audio, "duration": dur,
                    "words": src.get("words") or [], "images": imgs})
    song = OUTPUTS_DIR / f"video_{vid}" / "song" / "song.m4a"
    if song.exists():                       # kids-song: restore the single song track
        ctx.data["song_path"] = str(song)
        ctx.data["is_song"] = True
    return out


def _resume_filter(ctx: PipelineContext, stages: list[Stage]) -> list[Stage]:
    status = (ctx.video.status or "").lower()
    done = _STAGE_DONE_BY_STATUS.get(status, set())
    if "script" in done:                    # script already saved → rebuild sections from the Script row
        ctx.data["sections"] = _reconstruct_sections(ctx)  # (audio may be absent — Voice fills it)
    remaining = [s for s in stages if s.name not in done] or stages
    ctx.emit(level="info", stage="pipeline",
             message=f"▶ Resuming from '{status or 'start'}' — running: {', '.join(s.name for s in remaining)}")
    return remaining


def _select_stages(ctx: PipelineContext, stages: list[Stage], *,
                   only: list[str] | None, stop_after: str | None) -> list[Stage]:
    """Narrow the run to the stages the caller asked for.

    ``only`` runs exactly those stages (redo one step: "just the images").
    ``stop_after`` runs from the start up to and including that stage, so the
    studio can hand the result back for review before spending time on the next
    one — the difference between a black box and a workbench.
    """
    if only:
        wanted = {n.strip().lower() for n in only if n and n.strip()}
        picked = [s for s in stages if s.name.lower() in wanted]
        if not picked:
            raise ValueError(f"no such stage(s): {', '.join(sorted(wanted))}")
        # Every stage after `script` reads the written sections. Without them the
        # stage runs, finds nothing, and reports success — a green tick over an
        # empty result. Say what is actually missing instead.
        needs_script = wanted - {"script"}
        if needs_script and not ctx.data.get("sections"):
            raise ValueError(
                f"cannot run {', '.join(sorted(needs_script))} yet — this video has no "
                "script. Run the script stage first.")
        ctx.emit(level="info", stage="pipeline",
                 message=f"▶ Running only: {', '.join(s.name for s in picked)}")
        return picked
    if stop_after:
        target = stop_after.strip().lower()
        names = [s.name.lower() for s in stages]
        if target not in names:
            raise ValueError(f"no such stage: {stop_after}")
        picked = stages[: names.index(target) + 1]
        ctx.emit(level="info", stage="pipeline",
                 message=f"▶ Running up to '{target}', then pausing for review")
        return picked
    return stages


async def run_pipeline(ctx: PipelineContext, resume: bool = False, *,
                       only: list[str] | None = None,
                       stop_after: str | None = None) -> None:
    stages = _build_stages(ctx)
    if resume:
        stages = _resume_filter(ctx, stages)
    partial = bool(only or stop_after)
    if partial:
        # A partial run needs whatever earlier stages produced, so rebuild the
        # section contract from the saved Script row + the files already on disk.
        if not ctx.data.get("sections"):
            ctx.data["sections"] = _reconstruct_sections(ctx)
        stages = _select_stages(ctx, stages, only=only, stop_after=stop_after)
    total_w = sum(s.weight for s in stages) or 1.0
    done_w = 0.0

    ctx.emit(level="info", stage="pipeline",
             message=f"Starting pipeline for “{ctx.video.title or ctx.video.topic or 'new video'}” "
                     f"({ctx.video.fmt}) — {len(stages)} stages", progress=0.0)

    for stage in stages:
        if ctx.cancelled():
            ctx.emit(level="warn", stage="pipeline", message="Cancelled before " + stage.name)
            return
        _refresh_video(ctx)
        ctx.emit(level="info", stage=stage.name, message=f"▶ {stage.name}",
                 progress=done_w / total_w)
        try:
            await stage.run(ctx)
        except Exception as e:  # noqa: BLE001
            if stage.optional:
                ctx.emit(level="warn", stage=stage.name,
                         message=f"Optional stage '{stage.name}' failed (continuing): {e}")
            else:
                _set_video_status(ctx, VideoStatus.FAILED, error=str(e))
                ctx.emit(level="error", stage=stage.name,
                         message=f"Stage '{stage.name}' failed: {e}")
                raise
        done_w += stage.weight
        ctx.emit(level="success", stage=stage.name, message=f"✔ {stage.name}",
                 progress=done_w / total_w)

    _refresh_video(ctx)
    if partial:
        # A partial run stops mid-production on purpose, so do NOT claim the video
        # is READY — that would let an unrendered video into the approval queue.
        ctx.emit(level="success", stage="pipeline",
                 message=f"Paused after '{stages[-1].name}' — your turn", progress=1.0,
                 data={"video_id": ctx.video.id, "status": ctx.video.status,
                       "paused_after": stages[-1].name})
        return
    # If the upload stage already published, keep that status; else mark READY.
    if ctx.video.status not in (VideoStatus.PUBLISHED, VideoStatus.SCHEDULED):
        _set_video_status(ctx, VideoStatus.READY)
    ctx.emit(level="success", stage="pipeline",
             message="Pipeline finished", progress=1.0,
             data={"video_id": ctx.video.id, "status": ctx.video.status})


# ── helpers ──────────────────────────────────────────────────────────────
def _refresh_video(ctx: PipelineContext) -> None:
    with session_scope() as s:
        v = s.get(Video, ctx.video.id)
        if v:
            s.expunge(v)
            ctx.video = v


def _set_video_status(ctx: PipelineContext, status: str, *, error: str | None = None) -> None:
    from ..events import bus
    with session_scope() as s:
        v = s.get(Video, ctx.video.id)
        if v:
            v.status = status
            v.updated_at = datetime.utcnow()
            if error:
                v.meta = {**(v.meta or {}), "last_error": error[:500]}
            s.add(v)
            s.flush()
            s.refresh(v)
            s.expunge(v)
            ctx.video = v
    bus.entity_update("video", {"id": ctx.video.id, "status": status})
