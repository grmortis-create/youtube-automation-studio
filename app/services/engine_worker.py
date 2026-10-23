"""Clip-engine worker — runs the vendored BridgeClip engine in its own process.

Started by :mod:`app.services.smartclip` as ``python -m app.services.engine_worker``
with ONE JSON request on stdin. It writes JSON lines on stdout and nothing else:

    {"type": "progress", "percent": 42.0, "step": "Planning viral clips..."}
    {"type": "result", ...}
    {"type": "error", "message": "..."}

Why a separate process: the engine runs FFmpeg from executor threads, so
cancelling an asyncio task would leave renders running. Killing this process
tree is the one reliable "stop".

What changes against the original engine (everything else is untouched):
  * speech-to-text → the studio's local faster-whisper (``LocalWhisper``),
    reading the transcript the parent already cached — no OpenRouter, no cost;
  * clip planning → the studio's own LLM chain (``HostPlanner``: Groq / Gemini /
    …), with the engine's prompt, JSON schema, retries and sentence snapping;
  * paid extras (layout vision, Jev review, web research) stay switched off —
    framing runs on the engine's local face tracking.

Actions:
  ``auto``   — find the best moments in a source and render them (9:16 or 16:9)
  ``render`` — render one exact window (the manual editor's in/out points)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import traceback
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "app" / "vendor"
TOOLS_FFMPEG = ROOT / "tools" / "ffmpeg"

_STDOUT = sys.stdout


def _out(obj: dict) -> None:
    _STDOUT.write(json.dumps(obj, default=str) + "\n")
    _STDOUT.flush()


def _setup(work_root: str, output_dir: str) -> None:
    """Environment the engine reads at first import of its settings."""
    os.environ["BRIDGECLIP_WORK_ROOT"] = work_root
    os.environ["LOCAL_MODE"] = "true"
    os.environ["LOCAL_OUTPUT_DIR"] = output_dir
    os.environ["LAYOUT_VISION_ENABLED"] = "false"
    os.environ["JEV_ENABLED"] = "false"
    os.environ["JEV_VISUAL_CONTEXT"] = "false"
    os.environ["SOURCE_CONTEXT_WEB_RESEARCH"] = "false"
    os.environ["PLANNER_REASONING_EFFORT"] = "low"
    os.environ.setdefault("PLANNER_MAX_OUTPUT_TOKENS", "8000")
    os.environ.pop("OPENROUTER_API_KEY", None)
    # The engine calls bare `ffmpeg` / `ffprobe`; ours come first.
    os.environ["PATH"] = str(TOOLS_FFMPEG) + os.pathsep + os.environ.get("PATH", "")
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))


# ── studio-backed engine services ──────────────────────────────────────────
def _make_services():
    from clip_engine.services.intelligence_planner import (IntelligencePlannerService,
                                                           IntelligencePlanningError,
                                                           VisualPlanningUnsupportedError)
    from clip_engine.services.transcription_service import (TranscriptionResult,
                                                            TranscriptionService)

    class LocalWhisper(TranscriptionService):
        """The studio's GPU faster-whisper transcript, in the engine's shapes."""

        async def transcribe(self, video_path, work_dir, language=None, translate_to_english=False,
                             keyterms=None, start_seconds=None, end_seconds=None):
            from app.services import transcribe as tr
            res = await asyncio.to_thread(tr.transcribe, video_path)
            return words_to_result(self, res, start_seconds, end_seconds, TranscriptionResult)

    class HostPlanner(IntelligencePlannerService):
        """The engine's planner prompt + schema, answered by the studio's LLM chain."""

        async def _call_openrouter(self, model, messages, fallback_models=None):
            parts = messages[1]["content"]
            if isinstance(parts, str):
                parts = [{"type": "text", "text": parts}]
            if any(p.get("type") == "image_url" for p in parts):
                raise VisualPlanningUnsupportedError("Selected planner requires a video with speech")
            schema = self._build_request_payload(model, [], messages)["response_format"]["json_schema"]["schema"]
            system = (messages[0]["content"] + "\n\nReturn ONLY one JSON object (no prose, no code fences) "
                      "that validates against this JSON schema:\n" + json.dumps(schema))
            prompt = "\n\n".join(p.get("text", "") for p in parts if p.get("type") == "text")
            try:
                text, served = await asyncio.to_thread(_host_llm, system, prompt,
                                                       int(self.settings.planner_max_output_tokens))
            except Exception as e:  # noqa: BLE001
                raise IntelligencePlanningError(f"studio LLM failed: {e}", retryable=True) from e
            return ({"model": f"studio/{served}",
                     "choices": [{"message": {"content": text}, "finish_reason": "stop"}]},
                    {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost": 0.0})

    return LocalWhisper, HostPlanner


def _host_llm(system: str, prompt: str, max_tokens: int) -> tuple[str, str]:
    """Walk the studio's REAL LLM chain (never the offline template writer)."""
    from app.providers import llm
    providers = llm.chain(include_template=False)
    if not providers:
        raise RuntimeError("no AI model is connected — add a Groq or Gemini key in Settings")
    errors = []
    for p in providers:
        try:
            text = p.complete(system, prompt, max_tokens=max_tokens, temperature=0.4, want_json=True)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{p.name}: {e}")
            continue
        if text and text.strip():
            return text, p.name
        errors.append(f"{p.name}: empty answer")
    raise RuntimeError(" | ".join(errors)[:600])


def words_to_result(svc, res: dict, start_s, end_s, result_cls):
    """Studio transcript {words:[{word,start,end}]} → engine TranscriptionResult."""
    duration = float(res.get("duration") or 0.0)
    words = res.get("words") or []
    if start_s is not None or end_s is not None:
        lo = (start_s or 0.0) - 5.0
        hi = (end_s if end_s is not None else 1e12) + 5.0
        words = [w for w in words if lo <= w["start"] <= hi]
    if duration <= 0 and words:
        duration = max(w["end"] for w in words)
    clean = []
    for w in words:
        txt = " ".join(str(w.get("word", "")).split())
        if not txt:
            continue
        s = max(0.0, float(w["start"]))
        e = min(max(s, float(w["end"])), duration + 0.9)
        clean.append({"word": txt, "start": s, "end": e})
    if not clean:
        return result_cls(segments=[], full_text="", language=res.get("language"),
                          duration_seconds=duration, provider="local", model=str(res.get("model", "")))
    r = svc._parse_openrouter_response({"text": " ".join(w["word"] for w in clean), "words": clean,
                                        "language": res.get("language") or None},
                                       duration, "local/faster-whisper")
    r.provider = "local"
    r.api_costs = None
    return r


# ── actions ────────────────────────────────────────────────────────────────
async def action_auto(req: dict) -> dict:
    from clip_engine.config import get_caption_preset
    from clip_engine.services.ai_clipping_pipeline import AIClippingPipeline, ClippingJobRequest

    LocalWhisper, HostPlanner = _make_services()
    last = [0.0]

    def progress(p) -> None:
        now = time.time()
        if now - last[0] < 0.7 and p.progress_percent < 100:
            return
        last[0] = now
        _out({"type": "progress", "percent": round(float(p.progress_percent or 0), 1),
              "step": p.current_step, "clips_done": p.clips_completed, "clips_total": p.total_clips})

    pipe = AIClippingPipeline(progress_callback=progress)
    pipe.transcription_service = LocalWhisper()
    pipe.intelligence_planner = HostPlanner()
    preset = req.get("caption_preset") or "pop"
    count = req.get("count")
    job = ClippingJobRequest(
        video_url=req["source_path"], job_id=req["job_id"],
        max_clips=int(count) if count else None, auto_clip_count=not count,
        duration_ranges=req.get("ranges") or ["short"],
        target_platform=req.get("platform") or "tiktok",
        include_captions=bool(req.get("captions", True)),
        caption_style=get_caption_preset(preset), caption_preset=preset,
        include_title=bool(req.get("title_card", True)),
        aspect_ratio=req.get("aspect") or "9:16",
        layout_style=req.get("layout") or "auto",
        pacing=req.get("pacing") or "tight",
        clip_request=req.get("clip_request") or None,
        keyterms=req.get("keyterms") or None,
        start_time_seconds=req.get("start"), end_time_seconds=req.get("end"),
        workflow="automatic",
    )
    result = await pipe.process_video(job)
    if result.output is None:
        raise RuntimeError(result.error or "the engine produced no clips")
    return {"type": "result", "status": str(getattr(result.status, "value", result.status)),
            "output": asdict(result.output), "seconds": round(result.processing_time_seconds, 1)}


async def action_render(req: dict) -> dict:
    """Render one window [start, end] of a source with smart framing + captions."""
    from clip_engine.config import get_caption_preset
    from clip_engine.services.rendering_service import RenderingService, RenderRequest
    from clip_engine.services.transcription_service import TranscriptionResult
    from clip_engine.services.video_downloader import VideoDownloaderService

    LocalWhisper, _ = _make_services()
    src = req["source_path"]
    meta = await VideoDownloaderService()._get_video_metadata_ffprobe(src)
    start_ms = int(round(float(req["start"]) * 1000))
    end_ms = int(round(float(req["end"]) * 1000))
    words = req.get("words")
    if words is None:
        from app.services import transcribe as tr
        res = await asyncio.to_thread(tr.transcribe, src)
    else:  # explicit words (e.g. a voice-over) in SOURCE time
        res = {"words": words, "duration": meta.duration_seconds, "language": req.get("language")}
    tres = words_to_result(LocalWhisper(), res, None, None, TranscriptionResult)
    segs = [s for s in tres.segments if s.end_time_ms > start_ms and s.start_time_ms < end_ms]
    preset = req.get("caption_preset") or "pop"
    out = req["output_path"]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    last = [0.0]

    def progress(detail, percent=None) -> None:
        now = time.time()
        if now - last[0] < 0.7:
            return
        last[0] = now
        _out({"type": "progress", "percent": round(float(percent or 0), 1), "step": str(detail)})

    rr = RenderRequest(
        video_path=src, output_path=out, start_time_ms=start_ms, end_time_ms=end_ms,
        source_width=meta.width, source_height=meta.height,
        transcript_segments=segs, include_captions=bool(req.get("captions", True)) and bool(segs),
        caption_style=get_caption_preset(preset),
        title_text=req.get("title") or None, include_title=bool(req.get("title_card", True)),
        emphasis_words=req.get("emphasis") or [],
        # The engine's channel banner doubles as the on-screen source credit.
        banner_platform="credit" if req.get("banner") else None,
        banner_channel_url=req.get("banner") or None,
        aspect_ratio=req.get("aspect") or "9:16", layout_style=req.get("layout") or "auto",
        pacing=req.get("pacing") or "natural", video_speed=float(req.get("speed") or 1.0),
        include_audio=True, apply_padding=bool(req.get("padding", True)), progress_callback=progress,
    )
    r = await RenderingService().render_clip(rr)
    return {"type": "result", "output_path": r.output_path, "duration_ms": r.duration_ms,
            "layout_type": r.layout_type, "removed_ms": r.removed_ms,
            "render_fallback": r.render_fallback, "shots": r.layout_shots}


def main() -> int:
    # Anything the engine (or a library) prints goes to stderr; stdout is the protocol.
    sys.stdout = sys.stderr
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        req = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        _out({"type": "error", "message": "bad request"})
        return 1
    _setup(req["work_root"], req["output_dir"])
    action = req.get("action", "auto")
    try:
        fn = {"auto": action_auto, "render": action_render}[action]
        res = asyncio.run(fn(req))
        _out(res)
        return 0
    except KeyError:
        _out({"type": "error", "message": f"unknown action {action}"})
        return 1
    except Exception as e:  # noqa: BLE001
        msg = str(e) or e.__class__.__name__
        try:
            from clip_engine.error_policy import safe_processing_error
            friendly = safe_processing_error(e)
        except Exception:  # noqa: BLE001
            friendly = ""
        _out({"type": "error", "message": msg[:600], "friendly": friendly,
              "kind": e.__class__.__name__, "trace": traceback.format_exc()[-2500:]})
        return 1


if __name__ == "__main__":
    sys.exit(main())
