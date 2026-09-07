"""Caption (subtitle) generation + upload for published YouTube videos.

This service turns a video's word-level timings into a standard SubRip (``.srt``)
file and pushes it to the published YouTube video via the Data API
``captions.insert`` endpoint. Real, uploaded captions massively help discovery
(YouTube indexes the transcript), accessibility, and watch time — the playbook
recommends always shipping a caption track.

It is built to **degrade gracefully** and never crash the publish:

  * ``build_srt_for_video(video_id)`` resolves the best available source of
    timings, in priority order:
      1. Per-word timings persisted on the freshest ``Script`` row's sections
         (``sections[i]["words"]`` are *relative to each section* — we offset
         them by the cumulative section durations to build a single global
         timeline, exactly like ``assemble._global_words``).
      2. The rendered ``.ass`` caption track left by the Assemble stage at
         ``data/outputs/video_<id>/assemble/captions.ass`` — we convert its
         dialogue lines straight to ``.srt`` (no word timings needed).
      3. ``None`` when neither exists, so callers simply skip captions.
  * ``upload_captions(youtube_video_id, srt_path)`` is a thin, exception-safe
    wrapper around :func:`app.services.youtube.upload_caption`.

All functions are BLOCKING (synchronous filesystem + HTTP). Async callers must
wrap them with ``asyncio.to_thread(...)``.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

from ..config import OUTPUTS_DIR
from ..db import session_scope
from . import subtitles, youtube

log = logging.getLogger("captions")


# ── public: build an SRT for a video ────────────────────────────────────────
def build_srt_for_video(video_id: int) -> Optional[str]:
    """Build (or rebuild) an ``.srt`` for ``video_id`` and return its path.

    Returns the path to a written ``.srt`` file, or ``None`` when no usable
    source of timings/captions exists (so the caller can quietly skip). Never
    raises — any failure is logged and yields ``None``.
    """
    try:
        out_dir = OUTPUTS_DIR / f"video_{video_id}" / "captions"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = str(out_dir / "captions.srt")

        # 1) Preferred: real per-word timings persisted on the Script sections.
        words = _global_words_for_video(video_id)
        if words:
            subtitles.build_srt(words, out_path)
            if _has_content(out_path):
                log.info("captions: built SRT from word timings for video %s", video_id)
                return out_path

        # 2) Fallback: convert the rendered .ass caption track to .srt.
        ass_path = _find_ass(video_id)
        if ass_path is not None:
            written = _ass_to_srt(ass_path, out_path)
            if written and _has_content(out_path):
                log.info("captions: built SRT from %s for video %s", ass_path.name, video_id)
                return out_path

        log.info("captions: no word timings or .ass track for video %s — skipping", video_id)
        return None
    except Exception as e:  # noqa: BLE001 — captions are best-effort
        log.warning("captions: failed to build SRT for video %s: %s", video_id, e)
        return None


# ── public: upload an SRT to a YouTube video ────────────────────────────────
def upload_captions(youtube_video_id: str, srt_path: str, *, language: str = "en",
                    name: str = "English") -> Optional[dict[str, Any]]:
    """Upload ``srt_path`` as a caption track on ``youtube_video_id``.

    Returns the API response dict on success or ``None`` on failure (logged).
    Never raises — a captions failure must not undo a successful publish.
    """
    if not youtube_video_id:
        return None
    if not srt_path or not Path(srt_path).exists():
        log.info("captions: no SRT file at %s — nothing to upload", srt_path)
        return None
    try:
        return youtube.upload_caption(youtube_video_id, srt_path,
                                      language=language, name=name)
    except youtube.YouTubeAuthError as e:
        log.warning("captions: not connected, cannot upload (%s)", e)
        return None
    except Exception as e:  # noqa: BLE001
        log.warning("captions: upload failed for %s: %s", youtube_video_id, e)
        return None


# ── word-timeline reconstruction (mirrors assemble._global_words) ───────────
def _global_words_for_video(video_id: int) -> list[dict]:
    """Return a single global word timeline for the video, or ``[]``.

    Reads the freshest ``Script`` row's sections. Each section's words are
    stored *relative to the start of that section*; we add the cumulative sum of
    preceding section durations to place them on the whole-video timeline.
    """
    sections = _load_script_sections(video_id)
    if not sections:
        return []

    words: list[dict] = []
    offset = 0.0
    for sec in sections:
        sec_words = sec.get("words") or []
        for w in sec_words:
            word = str(w.get("word", "")).strip()
            if not word:
                continue
            start = _f(w.get("start")) + offset
            end = _f(w.get("end")) + offset
            words.append({"word": word, "start": start, "end": max(end, start)})
        offset += _f(sec.get("duration"))
    return words


def _load_script_sections(video_id: int) -> list[dict]:
    """Return the freshest ``Script.sections`` for a video (detached) or ``[]``."""
    try:
        from sqlmodel import select

        from ..models import Script
        with session_scope() as s:
            row = s.exec(
                select(Script).where(Script.video_id == video_id)
                .order_by(Script.id.desc())  # type: ignore[union-attr]
            ).first()
            if row and row.sections:
                return [dict(x) for x in row.sections]
    except Exception as e:  # noqa: BLE001
        log.warning("captions: could not load script sections for %s: %s", video_id, e)
    return []


# ── .ass → .srt conversion (fallback path) ──────────────────────────────────
def _find_ass(video_id: int) -> Optional[Path]:
    """Locate the rendered caption track for a video, if any."""
    base = OUTPUTS_DIR / f"video_{video_id}" / "assemble"
    candidate = base / "captions.ass"
    if candidate.exists():
        return candidate
    # Be forgiving about exact filename — accept any .ass in the assemble dir.
    if base.exists():
        for p in sorted(base.glob("*.ass")):
            return p
    return None


# ``Dialogue: 0,0:00:01.20,0:00:03.40,Default,,0,0,0,,SOME TEXT``
_DIALOGUE_RE = re.compile(
    r"^Dialogue:\s*[^,]*,\s*([0-9:.]+)\s*,\s*([0-9:.]+)\s*,(?:[^,]*,){6}(.*)$"
)
# inline ASS override blocks like {\an8} or {\pos(..)}
_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")


def _ass_to_srt(ass_path: Path, out_path: str) -> bool:
    """Convert an ``.ass`` subtitle file's dialogue events to ``.srt``.

    Returns ``True`` when at least one cue was written.
    """
    try:
        text = ass_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        log.warning("captions: could not read %s: %s", ass_path, e)
        return False

    cues: list[tuple[float, float, str]] = []
    for line in text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        m = _DIALOGUE_RE.match(line)
        if not m:
            continue
        start = _parse_ass_time(m.group(1))
        end = _parse_ass_time(m.group(2))
        raw = m.group(3)
        cue = _clean_ass_text(raw)
        if not cue:
            continue
        if end <= start:
            end = start + 0.5
        cues.append((start, end, cue))

    if not cues:
        return False

    cues.sort(key=lambda c: c[0])
    out_lines: list[str] = []
    for i, (start, end, cue) in enumerate(cues, 1):
        out_lines.append(
            f"{i}\n{_fmt_srt(start)} --> {_fmt_srt(end)}\n{cue}\n"
        )
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(out_lines), encoding="utf-8")
    return True


def _clean_ass_text(raw: str) -> str:
    """Strip ASS override tags + normalise line breaks to plain caption text."""
    s = _ASS_OVERRIDE_RE.sub("", raw)
    s = s.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    # collapse stray runs of whitespace within each line
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln).strip()


def _parse_ass_time(t: str) -> float:
    """Parse an ASS timestamp ``H:MM:SS.cs`` into seconds."""
    t = t.strip()
    parts = t.split(":")
    try:
        if len(parts) == 3:
            h, m, s = parts
            return int(h) * 3600 + int(m) * 60 + float(s)
        if len(parts) == 2:
            m, s = parts
            return int(m) * 60 + float(s)
        return float(t)
    except (TypeError, ValueError):
        return 0.0


def _fmt_srt(t: float) -> str:
    """Format seconds as an SRT timestamp ``HH:MM:SS,mmm``."""
    if t < 0:
        t = 0.0
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    if ms == 1000:
        ms = 0
        s += 1
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ── tiny utils ───────────────────────────────────────────────────────────────
def _has_content(path: str) -> bool:
    try:
        p = Path(path)
        return p.exists() and p.stat().st_size > 0
    except Exception:  # noqa: BLE001
        return False


def _f(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0
