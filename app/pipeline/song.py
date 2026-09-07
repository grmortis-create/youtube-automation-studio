"""SongStage — the kids-channel replacement for VoiceStage.

Where VoiceStage narrates a documentary section-by-section, SongStage produces ONE
continuous SONG for the whole video and lays the scene visuals over it:

  * If a paid song provider is configured (Suno / ElevenLabs / Udio / Stability) it
    generates real music WITH SUNG VOCALS from the lyrics, then splits the song's
    runtime across the scenes (proportional to each line's length) so the animation
    tracks the music.
  * With NO key it still makes a complete, free sing-along: edge-TTS reads each lyric
    line (giving EXACT word timings → perfect karaoke captions) and a cheerful
    royalty-free instrumental bed (Kevin MacLeod, CC-BY) is ducked underneath.

Output contract (consumed by Assets → Assemble, same as VoiceStage):
  ctx.data["sections"]  — each scene gets {duration, words, audio:None}
  ctx.data["song_path"] — the single full-length audio track (the "narration")
  ctx.data["is_song"]   — True (Assemble uses the song as the audio + kids captions)
Advances Video.status to VOICED and sets Video.duration_sec.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from sqlmodel import select

from ..config import MUSIC_DIR, VOICES_DIR, settings
from ..db import session_scope
from ..models import Asset, Script, Video, VideoStatus, utcnow
from ..providers import song as song_provider
from ..providers import tts as tts_provider
from ..services import ffmpeg, music
from .base import PipelineContext, Stage


def _even_words(line: str, start: float, dur: float) -> list[dict]:
    """Spread a line's words evenly across [start, start+dur] for karaoke timing."""
    toks = (line or "").split()
    if not toks or dur <= 0:
        return []
    step = dur / len(toks)
    out, t = [], start
    for w in toks:
        out.append({"word": w, "start": round(t, 3), "end": round(t + step, 3)})
        t += step
    return out


def _scene_dur(line: str) -> float:
    return max(1.6, round(len((line or "").split()) / 2.2, 1))


class SongStage(Stage):
    name = "song"
    weight = 1.6
    optional = False

    def __init__(self) -> None:
        self._attrib = ""

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._render, ctx)

    # ── main ────────────────────────────────────────────────────────────
    def _render(self, ctx: PipelineContext) -> None:
        video_id = ctx.video.id
        if video_id is None:
            raise RuntimeError("SongStage: ctx.video has no id")

        sections = self._load_sections(video_id, ctx)
        if not sections:
            raise RuntimeError("SongStage: no scene sections found (script stage must run first)")

        lyrics, style, title = self._song_inputs(video_id, ctx, sections)
        target = float(settings.get("song_target_seconds", 75))
        wd = ctx.stage_dir("song")
        # AAC/M4A container — the mix/concat helpers encode AAC, so an .mp3 name
        # would make ffmpeg's mp3 muxer reject the stream.
        song_path = str(wd / "song.m4a")

        ctx.emit(level="info", stage=self.name,
                 message=f"Composing a song for “{title}” ({len(sections)} scenes).")

        used_real = False
        provider = "tts+music"
        has_vocals = False
        D = 0.0

        # 1) Try a real sung-vocals provider (paid). Graceful: None ⇒ free fallback.
        if song_provider.available():
            ctx.emit(level="info", stage=self.name,
                     message="Generating sung vocals via a configured song provider…")
            try:
                res = song_provider.generate_song(lyrics, style, song_path,
                                                  duration_hint=target, title=title)
            except Exception as e:  # noqa: BLE001 — provider must never break the stage
                res = None
                ctx.emit(level="warn", stage=self.name, message=f"song provider failed: {e}")
            if res and Path(res.get("path", song_path)).exists():
                used_real = True
                has_vocals = bool(res.get("has_vocals"))
                provider = res.get("provider", "song")
                D = ffmpeg.media_duration(song_path) or float(res.get("duration") or target)
                self._distribute(sections, D)
                ctx.emit(level="success", stage=self.name,
                         message=f"🎶 song via {provider} · {D:.0f}s · "
                                 f"{'sung vocals' if has_vocals else 'instrumental'}")

        # 2) Free fallback: TTS-read lyrics (exact word timings) + cheerful bed.
        if not used_real:
            D = self._free_singalong(ctx, sections, song_path, target)
            provider = "tts+music(free)"
            has_vocals = True

        # 3) Publish to the shared contract + advance status.
        ctx.data["sections"] = sections
        ctx.data["song_path"] = song_path
        ctx.data["is_song"] = True

        with session_scope() as s:
            v = s.get(Video, video_id)
            if v is not None:
                v.duration_sec = float(D)
                v.status = VideoStatus.VOICED
                if not used_real and self._attrib and self._attrib not in (v.description or ""):
                    v.description = (v.description or "").rstrip() + "\n\n" + self._attrib
                v.updated_at = utcnow()
                s.add(v)
            s.add(Asset(video_id=video_id, kind="audio", path=song_path, provider=provider,
                        prompt=title, meta={"duration": D, "has_vocals": has_vocals, "song": True}))

        ctx.emit(level="success", stage=self.name,
                 message=f"Song ready: {D:.0f}s ({'vocals' if has_vocals else 'instrumental'}) via {provider}.",
                 data={"duration_sec": round(D, 2), "provider": provider, "vocals": has_vocals},
                 progress=1.0)

    # ── helpers ─────────────────────────────────────────────────────────
    def _load_sections(self, video_id: int, ctx: PipelineContext) -> list[dict]:
        with session_scope() as s:
            rows = s.exec(select(Script).where(Script.video_id == video_id)
                          .order_by(Script.id.desc())).all()  # type: ignore[union-attr]
            if rows and rows[0].sections:
                return [dict(x) for x in rows[0].sections]
        script = ctx.data.get("script") or {}
        return [dict(x) for x in (script.get("sections") or [])]

    def _song_inputs(self, video_id: int, ctx: PipelineContext, sections: list[dict]):
        meta = ctx.video.meta or {}
        lyrics = ""
        with session_scope() as s:
            row = s.exec(select(Script).where(Script.video_id == video_id)
                         .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
            if row:
                lyrics = row.full_narration or ""
        if not lyrics:
            lyrics = meta.get("lyrics") or "\n".join(sec.get("narration", "") for sec in sections)
        style = (meta.get("song_style")
                 or "happy upbeat children's nursery rhyme, cheerful kids choir, ukulele, major key, wholesome")
        title = ctx.video.title or ctx.video.topic or "Kids Song"
        return lyrics, style, title

    def _distribute(self, sections: list[dict], D: float) -> None:
        """Split the real song's runtime across scenes ∝ each line's word count."""
        weights = [max(1, len((s.get("narration") or "").split())) for s in sections]
        tot = float(sum(weights)) or float(len(sections))
        for sec, w in zip(sections, weights):
            d = max(1.6, D * w / tot)
            sec["duration"] = d
            sec["words"] = _even_words(sec.get("narration", ""), 0.0, d)
            sec["audio"] = None

    def _free_singalong(self, ctx: PipelineContext, sections: list[dict],
                        song_path: str, target: float) -> float:
        """edge-TTS each lyric line (exact word timings) then duck a cheerful
        royalty-free instrumental under the whole thing."""
        voice = (getattr(ctx.channel, "default_voice", None)
                 or settings.get("default_voice", "en-US-AnaNeural"))
        rate = None
        if ctx.channel and getattr(ctx.channel, "settings", None):
            rate = ctx.channel.settings.get("tts_rate")
        vdir = VOICES_DIR / f"video_{ctx.video.id}"
        vdir.mkdir(parents=True, exist_ok=True)

        segs: list[str] = []
        for i, sec in enumerate(sections):
            line = (sec.get("narration") or "").strip()
            if not line:
                d = 1.0
                sil = str(vdir / f"sil_{i:03d}.m4a")
                ffmpeg.make_silence(d, sil)
                segs.append(sil)
                sec.update(duration=d, words=[], audio=None)
                continue
            seg = str(vdir / f"line_{i:03d}.mp3")
            r = None
            try:
                r = tts_provider.synthesize(line, seg, voice=voice, rate=rate)
            except Exception as e:  # noqa: BLE001
                ctx.emit(level="debug", stage=self.name, message=f"line {i} TTS failed: {e}")
            if r and Path(r.audio_path).exists():
                d = float(r.duration or 0.0) or _scene_dur(line)
                words = [{"word": w.word, "start": float(w.start), "end": float(w.end)}
                         for w in (r.words or [])] or _even_words(line, 0.0, d)
                segs.append(r.audio_path)
                sec.update(duration=d, words=words, audio=None)
            else:
                d = _scene_dur(line)
                sil = str(vdir / f"sil_{i:03d}.m4a")
                ffmpeg.make_silence(d, sil)
                segs.append(sil)
                sec.update(duration=d, words=_even_words(line, 0.0, d), audio=None)
            ctx.emit(level="info", stage=self.name,
                     message=f"sing-along line {i + 1}/{len(sections)} ({sec['duration']:.1f}s)",
                     progress=(i + 1) / float(len(sections)))

        voice_track = str(Path(song_path).parent / "voice.m4a")
        if segs:
            ffmpeg.concat_audio(segs, voice_track)
        else:
            ffmpeg.make_silence(target, voice_track)

        bed = self._instrumental(ctx)
        if bed:
            # gentle bed so the (spoken) vocal stays clearly on top for little ones
            ffmpeg.mix_audio(voice_track, bed, song_path, music_gain_db=-16.0, duck=True)
            ctx.emit(level="info", stage=self.name,
                     message=f"🎵 cheerful instrumental bed: {Path(bed).name}")
        else:
            ffmpeg.concat_audio([voice_track], song_path)
        return ffmpeg.media_duration(song_path) or sum(float(s.get("duration", 0)) for s in sections)

    def _instrumental(self, ctx: PipelineContext) -> str | None:
        """Download (cached) a cheerful royalty-free bed; set the CC-BY attribution."""
        mood = settings.get("kids_music_mood", "kids")
        if ctx.channel and ctx.channel.id is not None:
            dest = music.channel_music_dir(ctx.channel.id)
        else:
            dest = MUSIC_DIR / "kids"
        try:
            titles = music.download_mood(mood, dest, count=3)
        except Exception:  # noqa: BLE001
            titles = []
        tracks = sorted(p for p in Path(dest).glob("*.mp3") if p.stat().st_size > 50000)
        if not tracks:
            self._attrib = ""
            return None
        self._attrib = music.attribution_text(titles or [t.stem.replace("_", " ") for t in tracks[:1]])
        return str(tracks[(ctx.video.id or 0) % len(tracks)])
