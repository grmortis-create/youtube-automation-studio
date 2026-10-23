"""FastAPI application entrypoint for the YouTube Automation Studio control panel.

Run:  python -m app.main      (or)   uvicorn app.main:app --port 8099
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .config import CONFIG_DIR, WEB_DIR, settings
from .db import init_db, session_scope
from .jobs import manager
from .models import Channel, ChannelStatus
from .providers.base import ensure_loaded
from .routers import api as api_router
from .routers import ws as ws_router
from .routers import clips as clips_router
from .routers import features as features_router
from .routers import hunt as hunt_router
from .routers import live as live_router
from .routers import social as social_router
from .routers import studio as studio_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("studio")

PLAYBOOK_FILE = CONFIG_DIR / "viral_playbook.json"


def _seed_default_channel() -> None:
    """On first run create a starter channel from the researched niche (if available)."""
    with session_scope() as s:
        from sqlmodel import select
        if s.exec(select(Channel)).first():
            return
        niche = "Unexplained Mysteries"
        concept = "Bite-sized mysteries and the unexplained, engineered for curiosity-driven retention."
        persona = "calm, suspenseful documentary narrator"
        visual = "dark cinematic, high-contrast, moody, mysterious, atmospheric"
        if PLAYBOOK_FILE.exists():
            try:
                pb = json.loads(PLAYBOOK_FILE.read_text("utf-8"))
                rec = (pb.get("niche_recommendation") or {}).get("top_pick") or {}
                niche = rec.get("name", niche)
                concept = rec.get("why", concept)
                visual = rec.get("visual_approach", visual)
            except Exception:
                pass
        c = Channel(name=f"{niche} Channel", niche=niche, concept=concept, persona=persona,
                    visual_style=visual, status=ChannelStatus.EXPERIMENTAL, is_default=True,
                    default_voice=settings.get("default_voice"))
        s.add(c)
        log.info("seeded default channel: %s", niche)


def _clear_stuck_jobs() -> None:
    """A job still marked "running" is a leftover from a process that died mid-render.
    Nothing will ever finish it, so retire it on boot instead of letting it inflate
    the "running" counter forever."""
    from sqlmodel import select
    from .models import Job, JobStatus
    with session_scope() as s:
        stale = [j for j in s.exec(select(Job)).all()
                 if j.status in (JobStatus.RUNNING, JobStatus.QUEUED)]
        for j in stale:
            j.status = JobStatus.FAILED
            j.error = "interrupted — the studio restarted while this job was running"
            s.add(j)
    if stale:
        log.info("retired %d interrupted job(s) from the previous run", len(stale))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    ensure_loaded()
    _clear_stuck_jobs()
    _seed_default_channel()
    manager.start(asyncio.get_running_loop())
    scheduler = None
    try:
        from .services.scheduler import build_scheduler
        scheduler = build_scheduler()
        scheduler.start()
        log.info("scheduler started")
    except Exception as e:  # noqa: BLE001
        log.warning("scheduler not started: %s", e)
    # Live clipper: resume watching every enabled channel.
    try:
        from .services.live import manager as live_manager
        live_manager.start_all()
    except Exception as e:  # noqa: BLE001
        live_manager = None
        log.warning("live clipper not started: %s", e)
    log.info("YouTube Automation Studio ready on http://%s:%s",
             settings.get("host"), settings.get("port"))
    try:
        yield
    finally:
        if live_manager:
            with contextlib.suppress(Exception):
                live_manager.stop_all()
        if scheduler:
            with contextlib.suppress(Exception):
                scheduler.shutdown(wait=False)


app = FastAPI(title=settings.get("app_name"), lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(api_router.router)
app.include_router(ws_router.router)
app.include_router(clips_router.router)
app.include_router(features_router.router)
app.include_router(hunt_router.router)
app.include_router(live_router.router)
app.include_router(social_router.router)
app.include_router(studio_router.router)

if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


_PLACEHOLDER = """<!doctype html><html><head><meta charset=utf-8><title>YouTube Automation Studio</title>
<style>body{font-family:system-ui;background:#0b0f17;color:#e6edf3;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0}div{max-width:560px;padding:2rem;text-align:center}
code{background:#161b22;padding:.2rem .4rem;border-radius:4px}</style></head>
<body><div><h1>🎬 YouTube Automation Studio</h1>
<p>Backend is running. The control panel UI is being assembled.</p>
<p>API health: <code>/api/health</code> · Live events: <code>/ws</code></p></div></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    idx = WEB_DIR / "index.html"
    if idx.exists():
        return HTMLResponse(idx.read_text("utf-8"))
    return HTMLResponse(_PLACEHOLDER)


@app.get("/classic", response_class=HTMLResponse)
def classic():
    """The previous control panel — kept for the specialist tools (Clip Studio,
    social publishing, analytics, insights, strategy) that the new workbench
    does not cover yet."""
    page = WEB_DIR / "classic.html"
    if page.exists():
        return HTMLResponse(page.read_text("utf-8"))
    raise HTTPException(404, "classic panel not built — run scripts/build_classic_page.py")


def main():
    import uvicorn
    uvicorn.run("app.main:app", host=str(settings.get("host")),
                port=int(settings.get("port")), reload=False)


if __name__ == "__main__":
    main()
