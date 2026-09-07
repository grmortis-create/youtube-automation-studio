"""Pipeline stage contract + shared run context.

A pipeline is an ordered list of `Stage`s. Each stage mutates the DB rows for
its Video and stashes intermediate artefacts in `ctx.data`. The orchestrator
drives progress, emits live events, and persists Job state between stages.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import Settings
from ..models import Channel, Job, Video


@dataclass
class PipelineContext:
    job: Job
    video: Video
    channel: Channel
    settings: Settings
    workdir: Path
    emit: Callable[..., None]                 # emit(level=, stage=, message=, data=)
    data: dict[str, Any] = field(default_factory=dict)
    cancelled: Callable[[], bool] = lambda: False

    def stage_dir(self, name: str) -> Path:
        d = self.workdir / name
        d.mkdir(parents=True, exist_ok=True)
        return d


class Stage:
    """Override `name`, `weight`, and `run()`."""
    name: str = "stage"
    weight: float = 1.0                       # relative progress contribution
    optional: bool = False                    # failure won't abort the pipeline

    async def run(self, ctx: PipelineContext) -> None:  # pragma: no cover
        raise NotImplementedError
