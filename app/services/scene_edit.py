"""Redo one scene's picture, without re-running the illustration stage.

The assets stage illustrates every scene in one pass, which is right for a first
build and wrong for an edit: when a single image lands badly you want to change
that one prompt and see a new picture in a few seconds, not wait for the whole
video to be re-illustrated.

This module borrows the same provider cascade the stage uses, so a hand-made
image is produced exactly the way a pipeline image is.
"""
from __future__ import annotations

import logging
from pathlib import Path

from sqlmodel import select

from ..config import ASSETS_DIR, settings
from ..db import session_scope
from ..events import bus
from ..models import Asset, Channel, Script, Video

log = logging.getLogger("scene_edit")


def run_scene_image_job(job_id: int, params: dict, emit, cancelled) -> dict:
    """Job handler: regenerate the image for one scene of one video."""
    from ..jobs import _job_object
    from ..pipeline.assets import (AssetsStage, _img_query, _section_seed,
                                   _target_resolution, _topic_anchor)
    from ..pipeline.base import PipelineContext
    from ..config import OUTPUTS_DIR

    job = _job_object(job_id)
    vid = job.video_id
    index = int(params.get("index", 0))
    replace = bool(params.get("replace", True))

    with session_scope() as s:
        video = s.get(Video, vid)
        if video is None:
            raise ValueError(f"video {vid} not found")
        channel = s.get(Channel, video.channel_id) if video.channel_id else None
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if script is None or not script.sections:
            raise ValueError("this video has no script yet — write one first")
        sections = [dict(x) for x in script.sections]
        s.expunge(video)
        if channel:
            s.expunge(channel)
    if not 0 <= index < len(sections):
        raise ValueError(f"scene {index} does not exist (the script has {len(sections)})")

    sec = sections[index]
    width, height = _target_resolution(video.fmt)
    anchor = _topic_anchor(video.topic or video.title)
    style = (channel.visual_style if channel else "") or settings.get("default_visual_style", "")
    prompt = (sec.get("visual_prompt") or sec.get("heading") or anchor).strip()
    if style and style.lower() not in prompt.lower():
        prompt = f"{prompt}. {style}"
    query = _img_query(anchor, sec)

    out_dir = ASSETS_DIR / f"video_{vid}"
    out_dir.mkdir(parents=True, exist_ok=True)
    # A fresh filename per attempt: overwriting the old one leaves the browser
    # showing a cached picture and the user thinking nothing happened.
    existing = len(list(out_dir.glob(f"sec_{index:02d}_*")))
    out_path = str(out_dir / f"sec_{index:02d}_edit{existing}.png")

    emit(level="info", stage="scene_image",
         message=f"Scene {index + 1}: drawing “{prompt[:70]}”", progress=0.15)

    # The generator wants a PipelineContext only for its emit(); build a minimal one.
    ctx = PipelineContext(job=job, video=video, channel=channel, settings=settings,
                          workdir=OUTPUTS_DIR / f"video_{vid}", emit=emit,
                          cancelled=cancelled)
    stage = AssetsStage()
    result = stage._generate_image(prompt, query, out_path, width, height,
                                   _section_seed(vid, index) + existing, ctx, index,
                                   settings.get("image_priority"))

    if not Path(result["path"]).exists():
        raise RuntimeError("every image provider failed for this scene")

    with session_scope() as s:
        if replace:
            olds = [a for a in s.exec(select(Asset).where(Asset.video_id == vid)).all()
                    if a.kind == "image" and (a.meta or {}).get("section") == index]
            for a in olds:
                s.delete(a)
        s.add(Asset(video_id=vid, kind="image", path=result["path"], prompt=prompt,
                    provider=result["provider"],
                    meta={"section": index, "img": 0, "width": width, "height": height,
                          "real": result.get("real", False), "edited": True}))
        script = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
        if script:
            secs = [dict(x) for x in (script.sections or [])]
            if 0 <= index < len(secs):
                secs[index]["images"] = [result["path"]]
                secs[index]["image"] = result["path"]
                script.sections = secs
                s.add(script)

    emit(level="success", stage="scene_image",
         message=f"Scene {index + 1}: new image via {result['provider']}", progress=1.0,
         data={"section": index, "image": result["path"]})
    bus.entity_update("video", {"id": vid, "scene": index})
    return {"video_id": vid, "section": index, "path": result["path"],
            "provider": result["provider"]}
