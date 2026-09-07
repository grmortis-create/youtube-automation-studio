"""PuppetRenderStage — Tier-1 Kids Studio renderer.

For kids_song channels in render_mode 'puppet', this replaces the Assets+Assemble
slideshow: it takes the song produced by SongStage and animates the channel's mascot
(a 2.5D cut-out character with beat-synced motion + lip-flap) singing it → final mp4.
The 3D Blender renderer is the upgrade (render_mode 'blender3d').
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..config import settings
from ..db import session_scope
from ..models import Asset, Video, VideoStatus
from ..services import ffmpeg, puppet
from .base import PipelineContext, Stage


class PuppetRenderStage(Stage):
    name = "assemble"        # slots into the existing status/resume flow (→ ASSEMBLED)
    weight = 3.0

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._render, ctx)

    def _render(self, ctx: PipelineContext) -> None:
        song = ctx.data.get("song_path")
        if not song or not Path(song).exists():
            raise RuntimeError("puppet: no song_path produced by SongStage")
        st = (ctx.channel.settings if ctx.channel else {}) or {}
        char = st.get("character_png")
        if not char or not Path(char).exists():
            raise RuntimeError("puppet: channel has no character_png set "
                               "(set it in the Kids Studio tab)")
        scene = st.get("scene_png") if st.get("scene_png") and Path(st["scene_png"]).exists() else None
        W, H = settings.get("long_resolution", [1920, 1080])
        out = str(ctx.workdir / "final.mp4")

        ctx.emit(level="info", stage=self.name,
                 message=f"🎬 Animating {Path(char).stem} singing the song (2.5D puppet)…")
        puppet.animate(char, song, out, scene_png=scene, size=(int(W), int(H)),
                       fps=int(st.get("kids_fps", 24)), bpm=float(st.get("bpm", 112)),
                       mouth_anchor=tuple(st.get("mouth_anchor", [0.5, 0.45])),
                       char_scale=float(st.get("char_scale", 0.55)))
        dur = ffmpeg.media_duration(out)

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            v.video_path = out
            v.duration_sec = round(dur, 2)
            v.status = VideoStatus.ASSEMBLED
            s.add(v)
            s.add(Asset(video_id=v.id, kind="video", path=out, provider="puppet2d",
                        meta={"w": int(W), "h": int(H), "duration": dur}))
        ctx.data["video_path"] = out
        ctx.emit(level="success", stage=self.name,
                 message=f"Animated {dur:.0f}s kids video → {Path(out).name}",
                 data={"path": out, "duration": dur})
