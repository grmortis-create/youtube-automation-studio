"""In-process pub/sub event bus that powers the live control panel.

Every meaningful thing the pipeline does is `emit()`-ed. Emitting:
  * persists a JobEvent row (so history survives a refresh / restart), and
  * fans the event out to every connected WebSocket subscriber in real time.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from .db import session_scope
from .models import Job, JobEvent


def _json_default(o: Any):
    if isinstance(o, datetime):
        return o.isoformat()
    return str(o)


def dumps(obj: Any) -> str:
    return json.dumps(obj, default=_json_default)


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    # -- subscription (WebSocket side) ------------------------------------
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def _fanout(self, event: dict) -> None:
        dead = []
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self._subscribers.discard(q)

    def publish(self, event: dict) -> None:
        """Thread-safe fan-out (callable from worker threads)."""
        loop = self._loop
        if loop and loop.is_running():
            loop.call_soon_threadsafe(self._fanout, event)
        else:
            self._fanout(event)

    # -- emission (pipeline side) -----------------------------------------
    def emit(
        self,
        job_id: int | None,
        *,
        type: str = "log",
        level: str = "info",
        stage: str = "",
        message: str = "",
        data: dict | None = None,
        persist: bool = True,
    ) -> None:
        data = data or {}
        ts = datetime.utcnow()
        if persist and job_id is not None and type == "log":
            try:
                with session_scope() as s:
                    s.add(JobEvent(job_id=job_id, ts=ts, level=level,
                                   stage=stage, message=message, data=data))
            except Exception:
                pass
        self.publish({
            "type": type,
            "job_id": job_id,
            "ts": ts.isoformat(),
            "level": level,
            "stage": stage,
            "message": message,
            "data": data,
        })

    def job_update(self, job: Job) -> None:
        self.publish({
            "type": "job_update",
            "job_id": job.id,
            "ts": datetime.utcnow().isoformat(),
            "data": {
                "id": job.id,
                "type": job.type,
                "title": job.title,
                "status": job.status,
                "progress": round(job.progress, 4),
                "current_stage": job.current_stage,
                "video_id": job.video_id,
                "error": job.error,
            },
        })

    def entity_update(self, entity: str, payload: dict) -> None:
        """Notify the UI that a Video / Insight / Topic etc. changed."""
        self.publish({
            "type": "entity_update",
            "entity": entity,
            "ts": datetime.utcnow().isoformat(),
            "data": payload,
        })


bus = EventBus()
