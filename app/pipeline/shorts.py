"""ShortsStage — auto-cut MULTIPLE vertical Shorts from one long video.

Instead of a single Short from the opening, this cuts ONE Short per story/part of
the video, each a self-contained hook: the segment's headline as a bold banner up
top, big word-synced captions, the segment's own visuals reframed to 9:16, and a
"WATCH THE FULL VIDEO" CTA card at the end — so each Short funnels its viewers into
the main video. Stored in Video.meta["shorts"] (+ Asset rows, kind="short");
Video.short_path keeps the first for backward compatibility.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..config import settings
from ..db import session_scope
from ..models import Asset, Video
from ..services import ffmpeg, subtitles
from .base import PipelineContext, Stage

_SKIP_HEADINGS = {"intro", "subscribe", "outro", "cta", "hook", "subscribe!"}


class ShortsStage(Stage):
    name = "shorts"
    weight = 1.2
    optional = True

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._render_all, ctx)

    # ── drive all the per-part Shorts ────────────────────────────────────
    def _render_all(self, ctx: PipelineContext) -> None:
        sections = ctx.data.get("sections") or []
        eligible: list[tuple[dict, list[str]]] = []
        for sec in sections:
            head = (sec.get("heading") or "").strip().lower()
            if head in _SKIP_HEADINGS:
                continue
            if not (sec.get("audio") and Path(sec["audio"]).exists()):
                continue
            imgs = [p for p in (sec.get("images") or ([sec.get("image")] if sec.get("image") else []))
                    if p and Path(p).exists()]
            if not imgs:
                continue
            eligible.append((sec, imgs))

        if not eligible:
            ctx.emit(level="warn", stage=self.name, message="no eligible sections for Shorts")
            return
        max_n = max(1, int(settings.get("max_shorts", 8) or 1))
        chosen = eligible[:max_n]

        W, H = settings.get("short_resolution", [1080, 1920])
        W, H = int(W), int(H)
        fps = int(settings.get("short_fps", 30))
        want_caps = bool(settings.get("shorts_captions", True))
        if ctx.channel and getattr(ctx.channel, "settings", None) and "shorts_captions" in ctx.channel.settings:
            want_caps = bool(ctx.channel.settings.get("shorts_captions"))
        cta = settings.get("shorts_cta", "WATCH THE FULL VIDEO")

        ctx.emit(level="info", stage=self.name,
                 message=f"Cutting {len(chosen)} Shorts (one per part) @ {W}x{H} to funnel into the full video…")
        made: list[dict] = []
        for idx, (sec, imgs) in enumerate(chosen):
            if ctx.cancelled():
                break
            try:
                m = self._render_one(ctx, sec, imgs, idx, W, H, fps, want_caps, cta)
                if m:
                    made.append(m)
                    ctx.emit(level="info", stage=self.name,
                             message=f"Short {idx + 1}/{len(chosen)} ({m['seconds']:.0f}s): "
                                     f"“{(sec.get('heading') or '')[:34]}”",
                             progress=(idx + 1) / len(chosen))
            except Exception as e:  # noqa: BLE001 — one bad short never sinks the rest
                ctx.emit(level="warn", stage=self.name, message=f"short {idx + 1} failed: {e}")

        if made:
            with session_scope() as s:
                v = s.get(Video, ctx.video.id)
                v.short_path = made[0]["path"]
                meta = dict(v.meta or {})
                meta["shorts"] = made
                v.meta = meta
                s.add(v)
                for m in made:
                    s.add(Asset(video_id=v.id, kind="short", path=m["path"], provider="ffmpeg", meta=m))
            ctx.data["shorts"] = [m["path"] for m in made]
        ctx.emit(level="success", stage=self.name,
                 message=f"Built {len(made)} Shorts (one per story) to drive viewers → the full video.")

    # ── render one Short from one section ────────────────────────────────
    def _render_one(self, ctx: PipelineContext, sec: dict, imgs: list[str], idx: int,
                    W: int, H: int, fps: int, want_caps: bool, cta: str) -> dict | None:
        wd = ctx.stage_dir("shorts")
        budget = float(settings.get("max_short_seconds", 58))
        secdur = max(2.0, float(sec.get("duration", 0.0)) or 2.0)
        audio = sec["audio"]
        dur = secdur
        if secdur > budget:                       # trim a long segment to the Shorts budget
            trimmed = str(wd / f"a_{idx}.m4a")
            ffmpeg.run(["-i", audio, "-t", f"{budget:.2f}", "-c:a", "aac", "-b:a", "192k", trimmed])
            audio = trimmed
            dur = budget

        # reframe each visual onto a 9:16 canvas (whole image + blurred fill, no crop)
        vimgs: list[str] = []
        for j, im in enumerate(imgs):
            vp = str(wd / f"v_{idx}_{j}.png")
            try:
                ffmpeg.image_to_vertical(im, vp, size=(W, H))
                vimgs.append(vp)
            except Exception:  # noqa: BLE001
                vimgs.append(im)

        cta_hold = 1.8
        per = dur / len(vimgs)
        images = list(vimgs) + [vimgs[-1]]        # hold the last image under the CTA card
        durations = [per] * len(vimgs) + [cta_hold]
        total = dur + cta_hold

        # audio = the segment's narration + a short silence under the CTA card
        sil = str(wd / f"sil_{idx}.m4a")
        ffmpeg.make_silence(cta_hold, sil)
        full_audio = str(wd / f"audio_{idx}.m4a")
        ffmpeg.concat_audio([audio, sil], full_audio)

        ass = subtitles.build_short_ass(sec.get("words") or [], sec.get("heading") or "",
                                        str(wd / f"caps_{idx}.ass"), width=W, height=H,
                                        total_dur=total, cta=cta, captions=want_caps)
        out = str(ctx.workdir / f"short_{idx + 1:02d}.mp4")
        ffmpeg.render_slideshow(images, durations, full_audio, out, size=(W, H), fps=fps,
                                ass=ass, music=None, workdir=str(wd / f"r_{idx}"))
        return {"path": out, "index": idx + 1, "title": sec.get("heading") or f"Short {idx + 1}",
                "seconds": round(ffmpeg.media_duration(out), 1)}
