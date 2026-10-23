"""Smart clips — the BridgeClip engine, driven from the studio.

The engine (vendored under ``app/vendor/clip_engine``, MIT) is what makes a cut
look edited instead of chopped:

* **complete moments** — an LLM reads the whole transcript with the engine's
  rubric (hook, setup → payoff, no dangling references) and the edges snap to
  real sentence starts/ends;
* **smart 9:16 framing** — local face tracking per shot: speaker close-up,
  two-person split, screen + webcam, or whole frame when nothing fits;
* **pro captions** — 13 layered caption styles that stay off faces;
* **tight pacing** — dead air and filler words cut, laughter protected.

It runs in a worker process (:mod:`app.services.engine_worker`) so "Stop" can
kill FFmpeg too. Transcription happens HERE first (GPU, cached), so the worker
only reads the cache.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import random
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from ..config import CLIPS_DIR, DATA_DIR, LOGS_DIR, ROOT, settings
from ..db import session_scope
from ..models import Clip

log = logging.getLogger("smartclip")

ENGINE_DIR = DATA_DIR / "engine"
VENDOR = ROOT / "app" / "vendor"
TOOLS_FFMPEG = ROOT / "tools" / "ffmpeg"

DEFAULT_PRESET = "pop"


class EngineError(RuntimeError):
    pass


class Cancelled(EngineError):
    pass


# ── availability + catalogue ───────────────────────────────────────────────
def available() -> tuple[bool, str]:
    """Can the smart engine run here? (False, reason) names the missing piece."""
    if not (VENDOR / "clip_engine").is_dir():
        return False, "clip engine not installed (app/vendor/clip_engine missing)"
    if not (TOOLS_FFMPEG / "ffprobe.exe").exists() and not shutil.which("ffprobe"):
        return False, "ffprobe missing — put ffprobe.exe in tools/ffmpeg"
    try:
        import cv2  # noqa: F401
        import pydantic_settings  # noqa: F401
    except Exception as e:  # noqa: BLE001
        return False, f"missing python package: {e}"
    return True, ""


def _vendor_on_path() -> None:
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))


def caption_presets() -> list[dict]:
    """The engine's caption styles for the style picker ([] if unavailable)."""
    try:
        _vendor_on_path()
        os.environ.setdefault("BRIDGECLIP_WORK_ROOT", str(ENGINE_DIR / "work"))
        from clip_engine.config import get_available_presets
        return get_available_presets()
    except Exception as e:  # noqa: BLE001
        log.debug("caption presets unavailable: %s", e)
        return []


def layout_styles() -> list[dict]:
    return [
        {"id": "auto", "name": "Smart", "description": "Follows faces, splits two people, keeps screens readable."},
        {"id": "fill", "name": "Full frame", "description": "Always fills 9:16 and follows the speaker."},
        {"id": "fit", "name": "Whole frame", "description": "The full original frame over a blurred copy."},
    ]


def use_smart() -> bool:
    return str(settings.get("clip_engine", "smart")).lower() == "smart" and available()[0]


# ── worker process ─────────────────────────────────────────────────────────
def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=20)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def _run_worker(req: dict, *, emit: Callable | None = None,
                cancelled: Callable[[], bool] | None = None,
                timeout: float = 4 * 3600, stage: str = "engine") -> dict:
    ENGINE_DIR.mkdir(parents=True, exist_ok=True)
    req = {"work_root": str(ENGINE_DIR / "work"), "output_dir": str(ENGINE_DIR / "out"), **req}
    Path(req["work_root"]).mkdir(parents=True, exist_ok=True)
    Path(req["output_dir"]).mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"engine_{req.get('job_id', 'x')}.log"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    with open(log_path, "w", encoding="utf-8", errors="replace") as errlog:
        proc = subprocess.Popen([sys.executable, "-m", "app.services.engine_worker"], cwd=str(ROOT),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errlog,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=flags, env=env)
        assert proc.stdin and proc.stdout
        proc.stdin.write(json.dumps(req))
        proc.stdin.close()
        lines: queue.Queue = queue.Queue()

        def pump() -> None:
            for line in proc.stdout:  # type: ignore[union-attr]
                lines.put(line)
            lines.put(None)

        threading.Thread(target=pump, daemon=True).start()
        deadline = time.time() + timeout
        result: dict | None = None
        last_step = ""
        while True:
            if cancelled and cancelled():
                _kill_tree(proc)
                raise Cancelled("stopped")
            if time.time() > deadline:
                _kill_tree(proc)
                raise EngineError("the clip engine took too long")
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            kind = msg.get("type")
            if kind == "progress":
                step = str(msg.get("step") or "")
                if emit and step and step != last_step:
                    last_step = step
                    pct = msg.get("percent")
                    # only the whole-source run owns the job's progress bar; a
                    # single-window render runs inside a bigger job (remix, …)
                    prog = (0.1 + 0.88 * max(0.0, min(100.0, float(pct))) / 100.0
                            if stage == "engine" and isinstance(pct, (int, float)) else None)
                    emit(level="info", stage=stage, message=step, data={"percent": pct}, progress=prog)
            elif kind in ("result", "error"):
                result = msg
        proc.wait(timeout=30)
    if not result:
        tail = log_path.read_text("utf-8", errors="replace")[-800:] if log_path.exists() else ""
        raise EngineError(f"the clip engine stopped without an answer (exit {proc.returncode}). {tail}")
    if result.get("type") == "error":
        if result.get("trace"):
            with open(log_path, "a", encoding="utf-8", errors="replace") as f:
                f.write("\n--- worker traceback ---\n" + result["trace"])
        msg = result.get("friendly") or result.get("message") or "clip engine failed"
        detail = result.get("message") or ""
        if msg == "Processing failed" and detail:
            msg = detail
        raise EngineError(msg if not detail or detail in msg else f"{msg} — {detail}")
    return result


def _job_id(prefix: str) -> str:
    return f"{prefix}{int(time.time())}{random.randint(100, 999)}"


def _local(path_or_url: str) -> str:
    p = path_or_url or ""
    if p.startswith("file://"):
        p = p[7:]
        if os.name == "nt" and p.startswith("/") and len(p) > 2 and p[2] == ":":
            p = p[1:]
    return p


# ── public API ─────────────────────────────────────────────────────────────
def auto_clips(source_path: str, *, count: int | None = None, ranges: list[str] | None = None,
               aspect: str = "9:16", layout: str | None = None, pacing: str | None = None,
               caption_preset: str | None = None, title_card: bool | None = None,
               clip_request: str | None = None, keyterms: list[str] | None = None,
               origin: str = "import", source_video_id: int | None = None, meta: dict | None = None,
               emit: Callable | None = None, cancelled: Callable[[], bool] | None = None) -> list[dict]:
    """Find the best moments in ``source_path`` and render them. Returns the new
    Clip rows (status ``ready``), best first."""
    ok, why = available()
    if not ok:
        raise EngineError(why)
    from . import sources, transcribe
    if emit:
        emit(level="info", stage="transcribe", message="Reading every word (local Whisper)…")
    tr = transcribe.transcribe(source_path, emit=emit)
    if emit:
        emit(level="info", stage="transcribe",
             message=f"Transcript ready — {len(tr['words'])} words ({tr.get('device')}, {tr.get('model')})")
    preset = caption_preset or settings.get("clip_caption_preset", DEFAULT_PRESET)
    req = {"action": "auto", "job_id": _job_id("auto"), "source_path": str(source_path),
           "count": count, "ranges": ranges or ["short"], "aspect": aspect,
           "layout": layout or settings.get("clip_layout", "auto"),
           "pacing": pacing or settings.get("clip_pacing", "tight"),
           "caption_preset": preset,
           "title_card": settings.get("clip_title_card", True) if title_card is None else title_card,
           "clip_request": clip_request, "keyterms": keyterms}
    res = _run_worker(req, emit=emit, cancelled=cancelled)
    out = res.get("output") or {}
    info = sources.sidecar(source_path)
    made: list[dict] = []
    for art in sorted(out.get("clips") or [], key=lambda a: -(a.get("virality_score") or 0)):
        src_file = _local(art.get("s3_url", ""))
        if not src_file or not Path(src_file).exists():
            continue
        a, b = art["start_time_ms"] / 1000.0, art["end_time_ms"] / 1000.0
        words = transcribe.words_in(tr["words"], a, b)
        with session_scope() as s:
            c = Clip(source_video_id=source_video_id, source_path=str(source_path), origin=origin,
                     title=(art.get("summary") or "")[:120], caption=art.get("description") or art.get("summary") or "",
                     hashtags=[t for t in (art.get("tags") or []) if t][:8],
                     start_sec=round(a, 2), end_sec=round(b, 2), aspect=aspect, status="ready",
                     score=round(100 * float(art.get("virality_score") or 0), 1), auto=True,
                     words=words,
                     options={"engine": "smart", "caption_preset": preset, "layout": req["layout"],
                              "pacing": req["pacing"], "title_card": req["title_card"]},
                     meta={**(meta or {}), "engine": {"layout_type": art.get("layout_type"),
                                                      "render_fallback": art.get("render_fallback"),
                                                      "chapters": art.get("chapters"),
                                                      "duration_ms": art.get("duration_ms"),
                                                      "job_id": req["job_id"]},
                           "source": info, "seconds": round((art.get("duration_ms") or 0) / 1000, 1)})
            s.add(c)
            s.flush()
            s.refresh(c)
            cid = c.id
        dest_dir = CLIPS_DIR / f"clip_{cid}"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"clip_{cid}_{aspect.replace(':', 'x')}.mp4"
        shutil.move(src_file, dest)
        with session_scope() as s:
            c = s.get(Clip, cid)
            c.out_path = str(dest)
            s.add(c)
            s.flush()
            made.append(c.model_dump())
    shutil.rmtree(ENGINE_DIR / "out" / req["job_id"], ignore_errors=True)
    if not made:
        raise EngineError("the engine finished but no clip file came back")
    return made


def render_window(source_path: str, start: float, end: float, out_path: str, *,
                  title: str = "", aspect: str = "9:16", layout: str | None = None,
                  pacing: str = "natural", caption_preset: str | None = None,
                  captions: bool = True, title_card: bool | None = None,
                  words: list[dict] | None = None, banner: str = "",
                  emit: Callable | None = None,
                  cancelled: Callable[[], bool] | None = None) -> dict:
    """Render exactly [start, end] (seconds) of a source with smart framing and
    the engine's captions. ``words`` (SOURCE time) overrides the transcript —
    used for voice-overs. ``banner`` is a one-line on-screen credit."""
    ok, why = available()
    if not ok:
        raise EngineError(why)
    if words is None:
        from . import transcribe
        transcribe.transcribe(source_path, emit=emit)          # warm the cache for the worker
    req = {"action": "render", "job_id": _job_id("win"), "source_path": str(source_path),
           "start": float(start), "end": float(end), "output_path": str(out_path),
           "title": title, "aspect": aspect, "layout": layout or settings.get("clip_layout", "auto"),
           "pacing": pacing, "caption_preset": caption_preset or settings.get("clip_caption_preset", DEFAULT_PRESET),
           "captions": captions,
           "title_card": settings.get("clip_title_card", True) if title_card is None else title_card,
           "words": words, "banner": banner}
    try:
        return _run_worker(req, emit=emit, cancelled=cancelled, timeout=1800, stage="clip")
    finally:
        # the engine leaves its caption / title / banner layers next to the output
        ms = f"{int(round(float(start) * 1000))}-{int(round(float(end) * 1000))}"
        for name in (f"clip-{ms}.ass", f"title-{ms}.png", f"banner-{ms}.png"):
            try:
                (Path(out_path).parent / name).unlink(missing_ok=True)
            except OSError:
                pass
