"""Async job manager — the beating heart the control panel watches.

Every long-running action (full video pipeline, research, analytics pull,
learning pass, portfolio review, standalone upload) becomes a Job row and runs
as an asyncio task. Progress + logs stream to the UI via the event bus.

Job handlers are looked up lazily by type so a bug in one handler module can
never stop the whole app from booting.
"""
from __future__ import annotations

import asyncio
import traceback
from datetime import datetime
from typing import Awaitable, Callable

from .config import settings
from .db import session_scope
from .events import bus
from .models import Job, JobStatus, JobType, Video, Channel
from .pipeline.base import PipelineContext


class JobManager:
    def __init__(self) -> None:
        self._tasks: dict[int, asyncio.Task] = {}
        self._cancel: set[int] = set()
        self._sema: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        conc = int(settings.get("max_concurrent_jobs", 2) or 2)
        self._sema = asyncio.Semaphore(max(1, conc))
        bus.bind_loop(loop)

    # -- public API --------------------------------------------------------
    def submit(self, type: str, *, title: str = "", channel_id: int | None = None,
               video_id: int | None = None, params: dict | None = None) -> int:
        with session_scope() as s:
            job = Job(type=type, title=title or type, channel_id=channel_id,
                      video_id=video_id, params=params or {}, status=JobStatus.QUEUED)
            s.add(job)
            s.flush()
            jid = job.id
            s.refresh(job)
        bus.job_update(_job_snapshot(jid))
        assert self._loop is not None, "JobManager.start() not called"
        # submit() is usually called from a threadpool worker (sync FastAPI
        # endpoints), so schedule onto the loop thread-safely.
        fut = asyncio.run_coroutine_threadsafe(self._run(jid), self._loop)
        self._tasks[jid] = fut
        return jid

    def cancel(self, job_id: int) -> bool:
        if job_id in self._tasks:
            self._cancel.add(job_id)
            bus.emit(job_id, type="log", level="warn", stage="cancel",
                     message="cancellation requested", persist=False)
            return True
        return False

    def is_cancelled(self, job_id: int) -> bool:
        return job_id in self._cancel

    # -- emit helper handed to handlers / stages ---------------------------
    def make_emit(self, job_id: int) -> Callable:
        def emit(*, level: str = "info", stage: str = "", message: str = "",
                 data: dict | None = None, progress: float | None = None) -> None:
            if stage or progress is not None:
                try:
                    with session_scope() as s:
                        j = s.get(Job, job_id)
                        if j:
                            if stage:
                                j.current_stage = stage
                            if progress is not None:
                                j.progress = max(0.0, min(1.0, progress))
                            s.add(j)
                except Exception:
                    pass
            bus.emit(job_id, type="log", level=level, stage=stage, message=message, data=data or {})
            if stage or progress is not None:
                bus.job_update(_job_snapshot(job_id))
        return emit

    # -- worker ------------------------------------------------------------
    async def _run(self, job_id: int) -> None:
        assert self._sema is not None
        async with self._sema:
            emit = self.make_emit(job_id)
            _set_status(job_id, JobStatus.RUNNING, started=True)
            bus.job_update(_job_snapshot(job_id))
            emit(level="info", stage="start", message="Job started")
            try:
                result = await self._dispatch(job_id, emit)
                if self.is_cancelled(job_id):
                    _set_status(job_id, JobStatus.CANCELLED, finished=True)
                    emit(level="warn", stage="cancelled", message="Job cancelled", progress=1.0)
                else:
                    _set_status(job_id, JobStatus.SUCCEEDED, finished=True, result=result or {})
                    emit(level="success", stage="done", message="Job complete", progress=1.0)
                    _notify_job(job_id, True)
            except Exception as e:  # noqa: BLE001
                tb = traceback.format_exc()
                _set_status(job_id, JobStatus.FAILED, finished=True, error=f"{e}\n{tb[-1500:]}")
                emit(level="error", stage="error", message=f"Job failed: {e}",
                     data={"traceback": tb[-2000:]})
                _notify_job(job_id, False, str(e))
            finally:
                bus.job_update(_job_snapshot(job_id))
                self._tasks.pop(job_id, None)
                self._cancel.discard(job_id)

    async def _dispatch(self, job_id: int, emit: Callable) -> dict:
        with session_scope() as s:
            job = s.get(Job, job_id)
            jtype = job.type
            params = dict(job.params or {})
            channel_id = job.channel_id
            video_id = job.video_id

        cancelled = lambda: self.is_cancelled(job_id)  # noqa: E731

        if jtype == JobType.PIPELINE:
            from .pipeline import orchestrator
            ctx = _build_pipeline_context(job_id, video_id, channel_id, emit, cancelled)
            await orchestrator.run_pipeline(
                ctx, resume=bool(params.get("resume")),
                only=params.get("only"), stop_after=params.get("stop_after"))
            return {"video_id": ctx.video.id, "video_path": ctx.video.video_path,
                    "short_path": ctx.video.short_path, "thumbnail_path": ctx.video.thumbnail_path}

        if jtype == JobType.RESEARCH:
            from .pipeline import research
            return await asyncio.to_thread(research.run_research, job_id, params, emit, cancelled)

        if jtype == JobType.ANALYTICS:
            from .pipeline import analytics
            return await asyncio.to_thread(analytics.run_analytics, job_id, params, emit, cancelled)

        if jtype == JobType.LEARN:
            from .pipeline import learn
            return await asyncio.to_thread(learn.run_learn, job_id, params, emit, cancelled)

        if jtype == JobType.PORTFOLIO:
            from .services import portfolio
            return await asyncio.to_thread(portfolio.review_portfolio, job_id, params, emit, cancelled)

        if jtype == JobType.UPLOAD:
            from .pipeline import upload
            return await asyncio.to_thread(upload.run_upload_job, job_id, params, emit, cancelled)

        if jtype == JobType.CLIP:
            from .services import clipper
            return await asyncio.to_thread(clipper.run_clip_job, job_id, params, emit, cancelled)

        if jtype == JobType.PUBLISH:
            from .services import social_publish
            return await asyncio.to_thread(social_publish.run_publish_job, job_id, params, emit, cancelled)

        if jtype == JobType.SOCIAL_METRICS:
            from .services import social_publish
            return await asyncio.to_thread(social_publish.run_metrics_job, job_id, params, emit, cancelled)

        if jtype == JobType.SCENE_IMAGE:
            from .services import scene_edit
            return await asyncio.to_thread(scene_edit.run_scene_image_job, job_id, params, emit, cancelled)

        if jtype == JobType.COPILOT:
            from .services import copilot
            return await asyncio.to_thread(copilot.run_copilot_job, job_id, params, emit, cancelled)

        if jtype == JobType.FETCH:
            from .services import clipper
            return await asyncio.to_thread(clipper.run_clip_job, job_id,
                                           {**params, "action": "fetch"}, emit, cancelled)

        if jtype == JobType.HUNT:
            from .services import hunter
            return await asyncio.to_thread(hunter.run_hunt, job_id, params, emit, cancelled)

        if jtype == JobType.REMIX:
            from .services import remix
            return await asyncio.to_thread(remix.run_remix_job, job_id, params, emit, cancelled)

        if jtype == JobType.COMPILE:
            from .services import compiler
            return await asyncio.to_thread(compiler.run_compile_job, job_id, params, emit, cancelled)

        raise ValueError(f"unknown job type: {jtype}")


# ── module helpers ───────────────────────────────────────────────────────
def _build_pipeline_context(job_id, video_id, channel_id, emit, cancelled) -> PipelineContext:
    from .config import OUTPUTS_DIR
    with session_scope() as s:
        video = s.get(Video, video_id)
        if video is None:
            raise ValueError(f"pipeline job has no video (id={video_id})")
        channel = s.get(Channel, video.channel_id or channel_id)
        s.expunge(video)
        if channel:
            s.expunge(channel)
    workdir = OUTPUTS_DIR / f"video_{video_id}"
    workdir.mkdir(parents=True, exist_ok=True)
    job_row = _job_object(job_id)
    return PipelineContext(job=job_row, video=video, channel=channel, settings=settings,
                           workdir=workdir, emit=emit, cancelled=cancelled)


def _notify_job(job_id: int, ok: bool, err: str = "") -> None:
    """Best-effort outbound notification on job completion (Discord/Telegram/etc.)."""
    try:
        from .services.notify import notify
        j = _job_object(job_id)
        if not j:
            return
        if not ok:
            notify("failed", f"Job failed: {j.title}", err[:200])
        elif j.type == JobType.PIPELINE:
            notify("ready", f"🎬 Video ready: {j.title}", "Rendered — awaiting your approval in the queue.")
        elif j.type == JobType.UPLOAD:
            notify("published", f"🚀 Published: {j.title}", (j.result or {}).get("url", ""))
        elif j.type == JobType.FETCH or (j.type == JobType.CLIP
                                         and (j.params or {}).get("action") in ("smart", "fetch")):
            n = (j.result or {}).get("count", 0)
            notify("ready", f"✂ {n} clip(s) ready: {j.title}", "Review them in Clips.")
    except Exception:
        pass


def _job_object(job_id: int) -> Job:
    with session_scope() as s:
        j = s.get(Job, job_id)
        s.expunge(j)
        return j


def _job_snapshot(job_id: int) -> Job:
    return _job_object(job_id)


def _set_status(job_id: int, status: str, *, started=False, finished=False,
                result: dict | None = None, error: str | None = None) -> None:
    with session_scope() as s:
        j = s.get(Job, job_id)
        if not j:
            return
        j.status = status
        if started:
            j.started_at = datetime.utcnow()
        if finished:
            j.finished_at = datetime.utcnow()
        if result is not None:
            j.result = result
        if error is not None:
            j.error = error
        s.add(j)


manager = JobManager()
