"""Voice stage — turn the script's sections into word-synced narration audio.

Reads the :class:`~app.models.Script` row produced by the Script stage for the
current video, then for every section:

  * synthesizes the narration to ``VOICES_DIR/video_<id>/sec_<i>.mp3`` using the
    channel's default voice (Edge TTS, falling back to offline pyttsx3),
  * captures the audio duration and per-word timings (relative to the start of
    *that section*),
  * stores everything on a section dict in ``ctx.data["sections"]`` (the
    contract the Assets / Assemble / Shorts stages consume),
  * records an ``Asset(kind="audio")`` row for traceability.

Finally it sets ``Video.duration_sec`` to the sum of section durations and
advances ``Video.status`` to ``VideoStatus.VOICED``.

Resilience contract: a single bad section must never abort the whole video.
Each section is retried once, then forced through the offline pyttsx3 engine;
only if even that fails do we emit a clear ``silent`` section (zero-duration,
no audio) and carry on so the rest of the video can still be produced.
"""
from __future__ import annotations

import asyncio

from ..config import VOICES_DIR, settings
from ..db import session_scope
from ..models import Asset, Script, Video, VideoStatus, utcnow
from ..providers import tts as tts_provider
from ..providers.base import REGISTRY, TTSResult
from .base import PipelineContext, Stage


class VoiceStage(Stage):
    name = "voice"
    weight = 1.5
    optional = False

    async def run(self, ctx: PipelineContext) -> None:
        video_id = ctx.video.id
        if video_id is None:
            raise RuntimeError("VoiceStage: ctx.video has no id")

        # ── 1. load the Script row written by the Script stage ──────────
        script_sections = self._load_script_sections(video_id, ctx)
        if not script_sections:
            ctx.emit(level="error", stage=self.name,
                     message="No script sections found — cannot voice this video.")
            raise RuntimeError("VoiceStage: no script sections for video %s" % video_id)

        # Voice selection: channel default -> settings default.
        voice = (getattr(ctx.channel, "default_voice", None)
                 or settings.get("default_voice", "en-US-AriaNeural"))
        # Optional per-channel pacing (e.g. ASMR channels set tts_rate="-15%").
        rate = None
        if ctx.channel and getattr(ctx.channel, "settings", None):
            rate = ctx.channel.settings.get("tts_rate")

        out_dir = VOICES_DIR / f"video_{video_id}"
        out_dir.mkdir(parents=True, exist_ok=True)

        ctx.emit(level="info", stage=self.name,
                 message=f"Voicing {len(script_sections)} section(s) with voice '{voice}'.",
                 data={"voice": voice, "sections": len(script_sections)})

        sections: list[dict] = []
        total_duration = 0.0
        n = len(script_sections)

        # ── 2. synthesize each section ──────────────────────────────────
        for i, src in enumerate(script_sections):
            if ctx.cancelled():
                ctx.emit(level="warn", stage=self.name,
                         message=f"Cancelled before section {i + 1}/{n}.")
                raise RuntimeError("VoiceStage cancelled")

            narration = (src.get("narration") or "").strip()
            heading = src.get("heading") or f"Section {i + 1}"

            section: dict = {
                "heading": heading,
                "narration": narration,
                "visual_prompt": src.get("visual_prompt", "") or "",
                "broll_keywords": list(src.get("broll_keywords") or []),
                "audio": None,
                "duration": 0.0,
                "words": [],
            }
            # carry through optional per-section metadata (e.g. news channels:
            # the real source/url/og-image so the Assets stage can fetch them).
            for _k in ("news_url", "news_urls", "news_source", "news_image", "entity", "shots", "visual"):
                if src.get(_k):
                    section[_k] = src.get(_k)

            if not narration:
                # Nothing to say — keep the section so visuals/order stay aligned.
                ctx.emit(level="warn", stage=self.name,
                         message=f"Section {i + 1}/{n} '{heading}' has empty narration; skipping audio.")
                sections.append(section)
                continue

            out_path = out_dir / f"sec_{i:03d}.mp3"
            result = await self._synthesize_section(
                ctx, narration, str(out_path), voice=voice, index=i, total=n, rate=rate,
            )

            if result is None:
                # Every engine failed for this section — degrade to silence.
                ctx.emit(level="error", stage=self.name,
                         message=f"Section {i + 1}/{n} '{heading}' could not be voiced; "
                                 f"continuing with a silent gap.")
                sections.append(section)
                continue

            # Tighten pacing: trim edge-TTS's long trailing pause (and leave a small
            # uniform tail) so concatenated sections flow tight + professional.
            try:
                from ..services import ffmpeg as _ff
                tight_p = out_dir / f"sec_{i:03d}_t.m4a"
                _ff.tighten(result.audio_path, str(tight_p),
                            tail=float(settings.get("section_tail", 0.18)))
                if tight_p.exists() and _ff.media_duration(str(tight_p)) > 0.2:
                    result.audio_path = str(tight_p)
                    result.duration = _ff.media_duration(str(tight_p))
            except Exception:  # noqa: BLE001 — pacing is best-effort, never fatal
                pass

            duration = float(result.duration or 0.0)
            words = [
                {"word": w.word, "start": float(w.start), "end": float(w.end)}
                for w in (result.words or [])
            ]
            section["audio"] = result.audio_path
            section["duration"] = duration
            section["words"] = words
            sections.append(section)
            total_duration += duration

            # Persist an Asset row for this clip (best-effort).
            self._save_asset(video_id, result, heading)

            done = i + 1
            ctx.emit(level="success", stage=self.name,
                     message=f"voiced {done}/{n}, {total_duration:.1f}s",
                     data={"section": done, "of": n, "seconds": round(duration, 2),
                           "total_seconds": round(total_duration, 2),
                           "provider": result.provider, "words": len(words)},
                     progress=done / float(n))

        # ── 3. publish the sections + advance video status ──────────────
        ctx.data["sections"] = sections

        # Persist per-word timings back onto the Script row so post-hoc tools
        # (Clip Studio auto-cut + captions) reuse them without re-transcribing.
        try:
            self._persist_word_timings(video_id, sections)
        except Exception:  # noqa: BLE001 — never break voicing
            pass

        # Refine the SEO description with REAL chapter timestamps now that each
        # section's true length is known.
        refined_desc = None
        is_news = bool((ctx.video.meta or {}).get("is_news"))
        try:
            from ..services import seo
            script_data = ctx.data.get("script") or {}
            chapters = seo.build_chapters(sections)
            if is_news:
                # Keep the news description (hook + REAL source links) and just add
                # real-timestamp chapters — don't overwrite it with the generic template.
                with session_scope() as s0:
                    cur = s0.get(Video, video_id)
                    base = (cur.description if cur else "") or ""
                if chapters and "Chapters" not in base:
                    refined_desc = base.rstrip() + "\n\n⏱ Chapters\n" + chapters
                else:
                    refined_desc = base or None
            elif script_data.get("title"):
                merged_tags = seo.merge_tags(ctx.channel, script_data.get("tags"))
                refined_desc = seo.build_description(ctx.channel, script_data,
                                                    chapters_text=chapters, tags=merged_tags)
        except Exception:
            refined_desc = None

        voiced = sum(1 for s in sections if s.get("audio"))
        with session_scope() as s:
            v = s.get(Video, video_id)
            if v is not None:
                v.duration_sec = float(total_duration)
                v.status = VideoStatus.VOICED
                if refined_desc:
                    v.description = refined_desc
                v.updated_at = utcnow()
                s.add(v)

        ctx.emit(level="success", stage=self.name,
                 message=f"Narration complete: {voiced}/{n} section(s) voiced, "
                         f"{total_duration:.1f}s total.",
                 data={"voiced": voiced, "sections": n,
                       "duration_sec": round(total_duration, 2)},
                 progress=1.0)

    # ── helpers ─────────────────────────────────────────────────────────
    def _load_script_sections(self, video_id: int, ctx: PipelineContext) -> list[dict]:
        """Prefer the freshest Script DB row; fall back to ctx.data['script']."""
        with session_scope() as s:
            from sqlmodel import select

            rows = s.exec(
                select(Script).where(Script.video_id == video_id)
                .order_by(Script.id.desc())  # type: ignore[union-attr]
            ).all()
            if rows:
                secs = rows[0].sections or []
                if secs:
                    return [dict(x) for x in secs]

        # Fall back to whatever the Script stage left in the shared context.
        script = ctx.data.get("script") or {}
        secs = script.get("sections") or []
        if secs:
            ctx.emit(level="warn", stage=self.name,
                     message="Using ctx.data['script'] sections (no Script row found).")
            return [dict(x) for x in secs]
        return []

    async def _synthesize_section(self, ctx: PipelineContext, text: str, out_path: str,
                                  *, voice: str, index: int, total: int,
                                  rate: str | None = None) -> TTSResult | None:
        """Synthesize one section with: primary -> retry-once -> pyttsx3.

        Runs the *sync* provider helper in a worker thread (edge_tts is async
        internally but ``tts.synthesize`` is synchronous). Returns ``None`` only
        if absolutely every attempt failed.
        """
        # Attempt 1 + 2: the configured best provider (with built-in fallback).
        last_err: Exception | None = None
        for attempt in (1, 2):
            if ctx.cancelled():
                return None
            try:
                return await asyncio.to_thread(
                    tts_provider.synthesize, text, out_path, voice=voice, rate=rate,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                ctx.emit(level="warn", stage=self.name,
                         message=f"Section {index + 1}/{total} TTS attempt {attempt} failed: {exc}",
                         data={"attempt": attempt})

        # Last resort: force the offline pyttsx3 engine directly.
        offline = next((p for p in REGISTRY.get("tts", []) if p.name == "pyttsx3"), None)
        if offline is not None:
            ok, reason = offline.available()
            if ok:
                try:
                    ctx.emit(level="warn", stage=self.name,
                             message=f"Section {index + 1}/{total}: falling back to offline pyttsx3.")
                    return await asyncio.to_thread(
                        offline.synthesize, text, out_path, voice=None,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    ctx.emit(level="error", stage=self.name,
                             message=f"Section {index + 1}/{total} pyttsx3 fallback failed: {exc}")
            else:
                ctx.emit(level="error", stage=self.name,
                         message=f"Offline pyttsx3 unavailable: {reason}")

        if last_err is not None:
            ctx.emit(level="error", stage=self.name,
                     message=f"Section {index + 1}/{total} exhausted all TTS engines: {last_err}")
        return None

    def _persist_word_timings(self, video_id: int, sections: list[dict]) -> None:
        """Write measured per-word timings + section seconds back into the latest
        Script row so Clip Studio can auto-cut + caption without re-transcribing."""
        from sqlmodel import select
        with session_scope() as s:
            row = s.exec(select(Script).where(Script.video_id == video_id)
                         .order_by(Script.id.desc())).first()
            if not row or not row.sections:
                return
            secs = [dict(x) for x in row.sections]
            for i, sec in enumerate(secs):
                if i < len(sections):
                    sec["words"] = sections[i].get("words") or sec.get("words") or []
                    if sections[i].get("duration"):
                        sec["seconds"] = round(float(sections[i]["duration"]), 3)
            row.sections = secs
            s.add(row)

    def _save_asset(self, video_id: int, result: TTSResult, heading: str) -> None:
        """Record an audio Asset row (best-effort — never blocks the pipeline)."""
        try:
            with session_scope() as s:
                s.add(Asset(
                    video_id=video_id,
                    kind="audio",
                    path=result.audio_path,
                    provider=result.provider,
                    prompt=heading,
                    meta={"duration": float(result.duration or 0.0),
                          "words": len(result.words or [])},
                ))
        except Exception:  # noqa: BLE001 — telemetry only
            pass
