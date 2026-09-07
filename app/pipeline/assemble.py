"""AssembleStage — turn voiced + illustrated sections into the final video.

Consumes the ctx.data contract produced by Voice + Assets stages:
  ctx.data["sections"] = [ {heading, narration, visual_prompt, broll_keywords,
                            audio: <mp3>, duration: <sec>, words: [{word,start,end}],
                            image: <png>}, ... ]
Produces a finished mp4 (16:9 for long, 9:16 for short), sets Video.video_path /
duration_sec, writes a global word-synced .ass caption track, and records Assets.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..config import MUSIC_DIR, settings
from ..db import session_scope
from ..models import Asset, Channel, Video, VideoStatus
from ..providers.image import PlaceholderImage
from ..services import ffmpeg, subtitles
from .base import PipelineContext, Stage

_MUSIC_EXT = (".mp3", ".m4a", ".wav", ".aac", ".ogg")


def _tracks_in(folder: Path) -> list[Path]:
    if not folder.exists():
        return []
    return sorted(p for p in folder.glob("*") if p.suffix.lower() in _MUSIC_EXT)


def _pick_music(video: Video, channel: Channel | None) -> str | None:
    """Select a background-music bed, channel-aware and best-effort.

    Resolution order (first hit wins):
      1. A per-channel ambient bed — drop tracks into ``data/music/channel_<id>/``
         to give a channel its own signature sound (ideal for ASMR / ambience
         channels where every video should share the same calming bed).
      2. An explicit path in ``channel.settings["music"]`` (a single file).
      3. The per-video override ``video.meta["music"]`` (a single file).
      4. Any track in the global ``data/music/`` pool.
    Returns ``None`` (no music) if nothing is found — never raises.
    """
    # 1) per-channel bed folder: data/music/channel_<channel_id>/
    if channel and channel.id is not None:
        chan_tracks = _tracks_in(MUSIC_DIR / f"channel_{channel.id}")
        if chan_tracks:
            return str(chan_tracks[(video.id or 0) % len(chan_tracks)])

    # 2) explicit per-channel path in settings
    if channel and channel.settings:
        cm = channel.settings.get("music")
        if cm and Path(cm).exists():
            return cm

    # 3) explicit per-video override
    override = (video.meta or {}).get("music")
    if override and Path(override).exists():
        return override

    # 4) global pool
    tracks = _tracks_in(MUSIC_DIR)
    if not tracks:
        return None
    return str(tracks[(video.id or 0) % len(tracks)])


def _global_words(sections: list[dict]) -> list[dict]:
    words: list[dict] = []
    offset = 0.0
    for sec in sections:
        for w in sec.get("words", []) or []:
            words.append({"word": w.get("word", ""),
                          "start": float(w.get("start", 0.0)) + offset,
                          "end": float(w.get("end", 0.0)) + offset})
        offset += float(sec.get("duration", 0.0))
    return words


class AssembleStage(Stage):
    name = "assemble"
    weight = 3.0

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._render, ctx)

    def _render(self, ctx: PipelineContext) -> None:
        sections = ctx.data.get("sections") or []
        if not sections:
            raise RuntimeError("assemble: no voiced sections in ctx.data['sections']")

        is_short = ctx.video.fmt == "short"
        is_song = bool(ctx.data.get("is_song"))
        if is_short:
            W, H = settings.get("short_resolution", [1080, 1920])
            fps = int(settings.get("short_fps", 30))
            cap_style = "short"
        else:
            W, H = settings.get("long_resolution", [1920, 1080])
            fps = int(settings.get("long_fps", 30))
            cap_style = "kids" if is_song else "long"

        wd = ctx.stage_dir("assemble")

        # 1) flatten each section's images into per-image clips — the section's
        #    audio time is split EVENLY across its images so the picture changes
        #    several times per scene while audio/caption sync stays exact.
        img = PlaceholderImage()
        images, durations, audios, kinds = [], [], [], []
        for i, sec in enumerate(sections):
            secdur = max(0.6, float(sec.get("duration", 0.0)) or 2.0)
            imgs = [p for p in (sec.get("images") or ([sec.get("image")] if sec.get("image") else [])) if p]
            fixed: list[str] = []
            for j, im in enumerate(imgs):
                if im and Path(im).exists():
                    fixed.append(im)
                else:
                    fp = str(wd / f"bg_{i:03d}_{j}.png")
                    img.generate(sec.get("visual_prompt") or sec.get("heading") or ctx.video.topic,
                                 fp, width=W, height=H, seed=i * 10 + j)
                    fixed.append(fp)
            # the scene's visual units: a real video b-roll clip first (if any), then stills
            units: list[tuple[str, str]] = []
            clip = sec.get("clip")
            if clip and Path(clip).exists():
                units.append((clip, "video"))
                if is_song:
                    fixed = []        # song scene: the AI-animation clip IS the whole scene
            units.extend((im, "image") for im in fixed)
            if not units:
                fp = str(wd / f"bg_{i:03d}.png")
                img.generate(sec.get("visual_prompt") or sec.get("heading") or ctx.video.topic,
                             fp, width=W, height=H, seed=i)
                units = [(fp, "image")]
                ctx.emit(level="warn", stage=self.name, message=f"section {i}: used placeholder image")
            each = secdur / len(units)
            for src, kind in units:
                images.append(src)
                durations.append(each)
                kinds.append(kind)
            if sec.get("audio") and Path(sec["audio"]).exists():
                audios.append(sec["audio"])

        # 2) audio track: for kids channels this is ONE continuous song produced by
        #    the Song stage; otherwise it's the concat of per-section narration.
        song_path = ctx.data.get("song_path")
        has_song = bool(song_path and Path(song_path).exists())
        if has_song:
            narration = song_path
        else:
            if not audios:
                raise RuntimeError("assemble: no narration audio produced by voice stage")
            narration = str(wd / "narration.m4a")
            ffmpeg.concat_audio(audios, narration)

        # 3) word-synced captions across the whole timeline
        # Captions are per-channel optional (e.g. the AI-news channel runs caption-free).
        want_caps = True
        if ctx.channel and getattr(ctx.channel, "settings", None) is not None:
            want_caps = bool(ctx.channel.settings.get("captions", True))
        ass = None
        words = _global_words(sections) if want_caps else []
        if words:
            ass = subtitles.build_ass(words, str(wd / "captions.ass"),
                                      width=W, height=H, style=cap_style, karaoke=is_song)

        # 4) optional background music — channel-aware. Drop tracks into
        #    data/music/channel_<channel_id>/ to give a channel its own bed
        #    (great for ASMR/ambience), or into data/music/ for a global pool.
        # A song already contains its music/vocals, so don't add a second bed.
        music = None if has_song else _pick_music(ctx.video, ctx.channel)
        if music:
            ctx.emit(level="info", stage=self.name, message=f"background music: {Path(music).name}")

        # 5) render
        out = str(ctx.workdir / ("short.mp4" if is_short else "final.mp4"))
        ctx.emit(level="info", stage=self.name,
                 message=f"Rendering {len(images)} scenes @ {W}x{H} {fps}fps…")
        ffmpeg.render_slideshow(images, durations, narration, out,
                                size=(W, H), fps=fps, ass=ass, music=music, kinds=kinds,
                                workdir=str(wd / "render"))
        duration = ffmpeg.media_duration(out)

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            if is_short:
                v.short_path = out
            else:
                v.video_path = out
            v.duration_sec = round(duration, 2)
            v.status = VideoStatus.ASSEMBLED
            s.add(v)
            s.add(Asset(video_id=v.id, kind="video", path=out, provider="ffmpeg",
                        meta={"w": W, "h": H, "fps": fps, "duration": duration}))
        ctx.data["video_path" if not is_short else "short_path"] = out
        ctx.emit(level="success", stage=self.name,
                 message=f"Rendered {duration:.1f}s video → {Path(out).name}",
                 data={"path": out, "duration": duration})
