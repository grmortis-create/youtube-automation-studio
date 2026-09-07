"""Text-to-speech providers — narration audio + word-level timing.

Two backends, registered free-first:

  1. ``EdgeTTS`` (name="edge") — Microsoft Edge online neural voices via the
     ``edge_tts`` package. Free, no API key, requires internet. Gives us
     genuine word-by-word boundaries (great for karaoke-style captions).

  2. ``Pyttsx3TTS`` (name="pyttsx3") — fully offline SAPI5/eSpeak/NSSpeech
     fallback via ``pyttsx3``. No real word boundaries, so we distribute the
     measured audio duration evenly across the words.

Both produce a :class:`~app.providers.base.TTSResult` carrying:
    audio_path, duration (seconds), words=[WordMark(word, start, end)], provider

Selection: the module-level :func:`synthesize` helper uses
``pick("tts", settings.get("tts_priority"))`` and automatically falls back to
pyttsx3 if the chosen provider raises — the pipeline must never hard-fail just
because a voice could not be produced by the preferred engine.

Design notes
------------
* ``edge_tts`` is async; :meth:`TTSProvider.synthesize` is sync (per the
  provider contract). We therefore drive the coroutine to completion ourselves
  via :func:`_run_coro`, which transparently handles the "event loop already
  running" situation by off-loading to a fresh loop on a worker thread.
* In ``edge_tts`` >= 7 ``Communicate`` defaults to *SentenceBoundary*; we MUST
  pass ``boundary="WordBoundary"`` to receive per-word marks.
* WordBoundary ``offset`` / ``duration`` are in 100-nanosecond ticks, so we
  divide by 1e7 to get seconds.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import wave
from pathlib import Path
from typing import Any, Coroutine, TypeVar

from ..config import settings
from .base import TTSProvider, TTSResult, WordMark, pick, register

log = logging.getLogger("providers.tts")

_T = TypeVar("_T")


# ── async helper ─────────────────────────────────────────────────────────
def _run_coro(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run *coro* to completion from synchronous code.

    Normally we can just :func:`asyncio.run`. But if the caller is already
    inside a running event loop (e.g. someone forgot to ``to_thread`` us),
    ``asyncio.run`` raises ``RuntimeError: ... event loop is running``. In that
    case we spin up a brand-new loop on a dedicated thread and block on it, so
    the coroutine still completes without clashing with the outer loop.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No loop running in this thread — the simple, fast path.
        return asyncio.run(coro)

    # A loop is already running here; isolate the coroutine on its own thread.
    result: dict[str, Any] = {}

    def _worker() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            result["value"] = loop.run_until_complete(coro)
        except BaseException as exc:  # noqa: BLE001 — re-raised on the caller thread
            result["error"] = exc
        finally:
            try:
                loop.close()
            finally:
                asyncio.set_event_loop(None)

    t = threading.Thread(target=_worker, name="edge-tts-loop", daemon=True)
    t.start()
    t.join()
    if "error" in result:
        raise result["error"]
    return result["value"]  # type: ignore[return-value]


def _probe_duration(path: str) -> float:
    """Best-effort audio length in seconds. Tries mutagen (mp3/most formats),
    then the stdlib ``wave`` module, then returns 0.0 — never raises."""
    p = str(path)
    try:
        from mutagen import File as MutagenFile  # type: ignore

        mf = MutagenFile(p)
        if mf is not None and getattr(mf, "info", None) is not None:
            length = float(getattr(mf.info, "length", 0.0) or 0.0)
            if length > 0:
                return length
    except Exception as exc:  # noqa: BLE001
        log.debug("mutagen duration probe failed for %s: %s", p, exc)

    if p.lower().endswith(".wav"):
        try:
            with wave.open(p, "rb") as w:
                frames = w.getnframes()
                rate = w.getframerate() or 1
                return frames / float(rate)
        except Exception as exc:  # noqa: BLE001
            log.debug("wave duration probe failed for %s: %s", p, exc)

    return 0.0


# ── 1. Edge TTS (online, free, real word boundaries) ─────────────────────
class EdgeTTS(TTSProvider):
    """Microsoft Edge neural TTS via the ``edge_tts`` package."""

    name = "edge"
    free = True
    requires_key = None

    _voices_cache: list[dict] | None = None

    # available() is intentionally optimistic: edge needs internet, which we
    # can't cheaply verify, so we report True and let synthesize() throw +
    # the module-level fallback recover. We still confirm the import exists.
    def available(self) -> tuple[bool, str]:
        try:
            import edge_tts  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"edge_tts not importable: {exc}"
        return True, ""

    # -- voices ----------------------------------------------------------
    def voices(self) -> list[dict]:
        """Simplified, cached voice catalogue from ``edge_tts.list_voices()``.

        Each entry: ``{name, gender, locale, friendly}`` where *name* is the
        ShortName you pass to ``synthesize(voice=...)``. Failure -> ``[]``.
        """
        if EdgeTTS._voices_cache is not None:
            return EdgeTTS._voices_cache
        try:
            import edge_tts

            raw = _run_coro(edge_tts.list_voices())
            simplified: list[dict] = []
            for v in raw or []:
                simplified.append({
                    "name": v.get("ShortName") or v.get("Name") or "",
                    "gender": v.get("Gender", ""),
                    "locale": v.get("Locale", ""),
                    "friendly": v.get("FriendlyName", ""),
                })
            EdgeTTS._voices_cache = simplified
            return simplified
        except Exception as exc:  # noqa: BLE001
            log.warning("edge_tts.list_voices() failed: %s", exc)
            EdgeTTS._voices_cache = []
            return []

    # -- synthesis -------------------------------------------------------
    def synthesize(self, text: str, out_path: str, *,
                   voice: str | None = None, rate: str | None = None,
                   pitch: str | None = None) -> TTSResult:
        import edge_tts

        voice = voice or settings.get("default_voice", "en-US-AriaNeural")
        rate = rate or "+0%"
        pitch = pitch or "+0Hz"

        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        async def _do() -> tuple[bytes, list[WordMark]]:
            # boundary="WordBoundary" is REQUIRED on edge_tts>=7 to receive
            # per-word marks (the default is SentenceBoundary).
            comm = edge_tts.Communicate(
                text, voice, rate=rate, pitch=pitch, boundary="WordBoundary",
            )
            audio = bytearray()
            marks: list[WordMark] = []
            async for chunk in comm.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    data = chunk.get("data")
                    if data:
                        audio.extend(data)
                elif ctype == "WordBoundary":
                    # offset & duration are in 100-ns ticks -> seconds.
                    offset = float(chunk.get("offset", 0)) / 1e7
                    dur = float(chunk.get("duration", 0)) / 1e7
                    word = chunk.get("text", "") or ""
                    marks.append(WordMark(word, offset, offset + dur))
            return bytes(audio), marks

        audio_bytes, words = _run_coro(_do())
        if not audio_bytes:
            raise RuntimeError("edge_tts returned no audio (network/voice issue?)")
        out.write_bytes(audio_bytes)

        # Duration MUST be the measured FILE length, not words[-1].end: edge-tts
        # leaves real trailing audio (breath/silence) after the last word, so the
        # word-end under-reports length and drifts captions across concatenated
        # sections. Probe first; fall back to the last word mark only if probing fails.
        measured = _probe_duration(str(out))
        if measured > 0:
            duration = measured
        elif words:
            duration = words[-1].end
        else:
            duration = 0.0

        return TTSResult(audio_path=str(out), duration=float(duration),
                         words=words, provider=self.name)


# ── 2. pyttsx3 (offline fallback, approximate timings) ───────────────────
class Pyttsx3TTS(TTSProvider):
    """Offline TTS via ``pyttsx3`` (SAPI5 on Windows). Writes a WAV and
    distributes the measured duration evenly across the words."""

    name = "pyttsx3"
    free = True
    requires_key = None

    def available(self) -> tuple[bool, str]:
        try:
            import pyttsx3  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"pyttsx3 not importable: {exc}"
        return True, ""

    def voices(self) -> list[dict]:
        try:
            import pyttsx3

            eng = pyttsx3.init()
            out: list[dict] = []
            for v in eng.getProperty("voices") or []:
                langs = getattr(v, "languages", []) or []
                locale = ""
                if langs:
                    raw = langs[0]
                    locale = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw)
                gender = getattr(v, "gender", "") or ""
                out.append({
                    "name": getattr(v, "id", ""),
                    "gender": gender,
                    "locale": locale,
                    "friendly": getattr(v, "name", ""),
                })
            try:
                eng.stop()
            except Exception:  # noqa: BLE001
                pass
            return out
        except Exception as exc:  # noqa: BLE001
            log.warning("pyttsx3 voices() failed: %s", exc)
            return []

    def synthesize(self, text: str, out_path: str, *,
                   voice: str | None = None, rate: str | None = None,
                   pitch: str | None = None) -> TTSResult:
        import pyttsx3

        out = Path(out_path)
        # pyttsx3 writes WAV; coerce extension so the file is actually readable.
        if out.suffix.lower() != ".wav":
            out = out.with_suffix(".wav")
        out.parent.mkdir(parents=True, exist_ok=True)

        eng = pyttsx3.init()
        try:
            # Honour a requested voice id if it matches an installed voice.
            if voice:
                for v in eng.getProperty("voices") or []:
                    vid = getattr(v, "id", "")
                    vname = getattr(v, "name", "")
                    if voice == vid or voice.lower() in str(vname).lower():
                        eng.setProperty("voice", vid)
                        break
            # Translate an edge-style "+10%" rate into a words-per-minute nudge.
            if rate:
                try:
                    base = int(eng.getProperty("rate") or 200)
                    pct = float(str(rate).replace("%", "").replace("+", "")) / 100.0
                    eng.setProperty("rate", max(80, int(base * (1.0 + pct))))
                except Exception:  # noqa: BLE001
                    pass
            eng.save_to_file(text, str(out))
            eng.runAndWait()
        finally:
            try:
                eng.stop()
            except Exception:  # noqa: BLE001
                pass

        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError("pyttsx3 produced no audio file")

        duration = _probe_duration(str(out))
        words = _even_word_marks(text, duration)
        # If probing failed, derive a duration from the approximate marks.
        if duration <= 0 and words:
            duration = words[-1].end

        return TTSResult(audio_path=str(out), duration=float(duration),
                         words=words, provider=self.name)


def _even_word_marks(text: str, duration: float) -> list[WordMark]:
    """Distribute *duration* seconds evenly across the words in *text*.

    Used when an engine gives no real boundaries. Longer words get
    proportionally more time (weighted by character length) so the captions
    don't drift badly on uneven word lengths.
    """
    tokens = [w for w in text.split() if w.strip()]
    if not tokens:
        return []
    if duration <= 0:
        # No measured length — assume a steady ~2.7 words/sec speaking rate.
        duration = len(tokens) / 2.7

    weights = [max(1, len(t)) for t in tokens]
    total_w = float(sum(weights))
    marks: list[WordMark] = []
    cursor = 0.0
    for tok, w in zip(tokens, weights):
        span = duration * (w / total_w)
        marks.append(WordMark(tok, cursor, cursor + span))
        cursor += span
    return marks


# ── module-level helper with automatic fallback ──────────────────────────
def synthesize(text: str, out_path: str, **kw: Any) -> TTSResult:
    """Synthesize *text* to *out_path* using the configured best provider.

    Picks via ``pick("tts", settings.get("tts_priority"))`` and, if the primary
    provider raises (e.g. edge is offline), transparently falls back to the
    offline pyttsx3 engine. Raises only if *every* engine fails.

    Accepts the same keyword args as :meth:`TTSProvider.synthesize`
    (``voice``, ``rate``, ``pitch``).
    """
    priority = settings.get("tts_priority", ["edge", "pyttsx3"]) or ["edge", "pyttsx3"]
    primary = pick("tts", priority)

    errors: list[str] = []
    tried: list[str] = []

    if primary is not None:
        tried.append(primary.name)
        try:
            return primary.synthesize(text, out_path, **kw)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{primary.name}: {exc}")
            log.warning("TTS provider '%s' failed, falling back: %s", primary.name, exc)

    # Fallback chain: try pyttsx3 explicitly, then any other available provider.
    from .base import REGISTRY

    fallbacks: list[TTSProvider] = []
    for p in REGISTRY.get("tts", []):
        if p.name in tried:
            continue
        # Prefer pyttsx3 first in the fallback order.
        if p.name == "pyttsx3":
            fallbacks.insert(0, p)  # type: ignore[arg-type]
        else:
            fallbacks.append(p)  # type: ignore[arg-type]

    for p in fallbacks:
        ok, reason = p.available()
        if not ok:
            errors.append(f"{p.name}: unavailable ({reason})")
            continue
        tried.append(p.name)
        try:
            return p.synthesize(text, out_path, **kw)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{p.name}: {exc}")
            log.warning("Fallback TTS provider '%s' failed: %s", p.name, exc)

    raise RuntimeError(
        "all TTS providers failed (tried: "
        + ", ".join(tried or ["<none registered>"]) + ") -> "
        + " | ".join(errors)
    )


# ── registration (free-first order honours settings['tts_priority']) ─────
register(EdgeTTS())
register(Pyttsx3TTS())
