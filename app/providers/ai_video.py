"""Fully AI-GENERATED video providers (image->video & text->video).

Free-first and graceful: with NO API key configured every function returns None
(the caller then animates generated stills with Ken-Burns motion instead — the
pipeline never hard-fails for lack of a key). These functions NEVER raise; any
error is swallowed and reported as None.

**fal.ai is the primary path** (Kling turbo via `fal.run`), with Replicate and a
best-effort Runway fallback cascaded after it per `ai_video_priority`.

Note: `animate()` is the channel's workhorse — it feeds an already-generated
*still* (the same look the image stage produced) into an image->video model, so
motion clips keep the channel's visual identity consistent. `generate_video()`
is pure text->video for scenes with no source still.
"""
from __future__ import annotations

import base64
import logging
import time

import httpx

from ..config import settings

log = logging.getLogger("ai_video")
_UA = "YT-Automation-Studio/1.0"
_MIN_BYTES = 20000


# ── helpers ──────────────────────────────────────────────────────────────
def _client(timeout: float = 120, headers: dict | None = None) -> httpx.Client:
    h = {"User-Agent": _UA}
    if headers:
        h.update(headers)
    return httpx.Client(timeout=timeout, follow_redirects=True, headers=h)


def _download(url: str, out_path: str) -> str | None:
    """Fetch `url` into `out_path`; require a real (>20k) mp4. None on failure."""
    try:
        with _client(timeout=300) as c:
            r = c.get(url)
            r.raise_for_status()
            data = r.content
        if len(data) < _MIN_BYTES:
            log.debug("ai_video clip too small (%d bytes)", len(data))
            return None
        from pathlib import Path
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(data)
        return out_path
    except Exception as e:  # noqa: BLE001
        log.debug("ai_video download failed: %s", e)
        return None


def _find_video_url(obj) -> str | None:
    """Defensively dig a video URL out of an arbitrary provider response."""
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj if obj.startswith("http") else None
    if isinstance(obj, list):
        for item in reversed(obj):  # last output is usually the final render
            u = _find_video_url(item)
            if u:
                return u
        return None
    if isinstance(obj, dict):
        v = obj.get("video")
        if isinstance(v, dict) and v.get("url"):
            return v["url"]
        vids = obj.get("videos")
        if isinstance(vids, list) and vids:
            first = vids[0]
            if isinstance(first, dict) and first.get("url"):
                return first["url"]
            if isinstance(first, str) and first.startswith("http"):
                return first
        for k in ("url", "output", "video_url"):
            u = _find_video_url(obj.get(k))
            if u:
                return u
    return None


def _data_uri(image_path: str) -> str:
    b64 = base64.b64encode(open(image_path, "rb").read()).decode("ascii")
    return f"data:image/png;base64,{b64}"


# ── fal.ai (PRIMARY) ─────────────────────────────────────────────────────
def _fal(body: dict, model: str, out_path: str) -> str | None:
    key = settings.key("fal")
    if not key:
        return None
    headers = {"Authorization": f"Key {key}", "Content-Type": "application/json"}
    try:
        with _client(timeout=300, headers=headers) as c:
            r = c.post(f"https://fal.run/{model}", json=body)
            r.raise_for_status()
            data = r.json()
            # fal.run is usually synchronous; sometimes it queues with a poll url.
            url = _find_video_url(data)
            if not url:
                poll = data.get("status_url") or data.get("response_url")
                deadline = time.time() + 240
                while poll and time.time() < deadline:
                    time.sleep(5)
                    pr = c.get(poll)
                    pr.raise_for_status()
                    pdata = pr.json()
                    url = _find_video_url(pdata)
                    if url:
                        break
                    poll = pdata.get("status_url") or pdata.get("response_url") or poll
            if not url:
                return None
    except Exception as e:  # noqa: BLE001
        log.debug("fal request failed: %s", e)
        return None
    return _download(url, out_path)


def _fal_animate(image_path, out_path, prompt, duration, size) -> str | None:
    model = settings.get("fal_video_model", "fal-ai/kling-video/v2.5-turbo/pro/image-to-video")
    try:
        data_uri = _data_uri(image_path)
    except Exception as e:  # noqa: BLE001
        log.debug("fal image read failed: %s", e)
        return None
    body = {"image_url": data_uri, "prompt": prompt,
            "duration": "5" if round(duration) <= 7 else "10"}
    return _fal(body, model, out_path)


def _fal_generate(prompt, out_path, duration, size) -> str | None:
    model = settings.get("fal_text_video_model", "fal-ai/kling-video/v2.5-turbo/pro/text-to-video")
    body = {"prompt": prompt, "duration": "5",
            "aspect_ratio": "9:16" if size[1] > size[0] else "16:9"}
    return _fal(body, model, out_path)


# ── Replicate ────────────────────────────────────────────────────────────
def _replicate(input_payload: dict, out_path: str) -> str | None:
    key = settings.key("replicate")
    if not key:
        return None
    version = settings.get("replicate_video_model", "")
    if not version:
        return None  # user must set a model version hash in settings to use Replicate
    headers = {"Authorization": f"Token {key}", "Content-Type": "application/json"}
    try:
        with _client(timeout=60, headers=headers) as c:
            r = c.post("https://api.replicate.com/v1/predictions",
                       json={"version": version, "input": input_payload})
            r.raise_for_status()
            pred = r.json()
            get_url = (pred.get("urls") or {}).get("get")
            status = pred.get("status")
            deadline = time.time() + 240
            while get_url and status not in ("succeeded", "failed", "canceled") \
                    and time.time() < deadline:
                time.sleep(5)
                pr = c.get(get_url)
                pr.raise_for_status()
                pred = pr.json()
                status = pred.get("status")
            if status != "succeeded":
                return None
            url = _find_video_url(pred.get("output"))
            if not url:
                return None
    except Exception as e:  # noqa: BLE001
        log.debug("replicate request failed: %s", e)
        return None
    return _download(url, out_path)


def _replicate_animate(image_path, out_path, prompt, duration, size) -> str | None:
    try:
        data_uri = _data_uri(image_path)
    except Exception as e:  # noqa: BLE001
        log.debug("replicate image read failed: %s", e)
        return None
    return _replicate({"image": data_uri, "prompt": prompt}, out_path)


def _replicate_generate(prompt, out_path, duration, size) -> str | None:
    return _replicate({"prompt": prompt}, out_path)


# ── Runway (best-effort) ─────────────────────────────────────────────────
def _runway_animate(image_path, out_path, prompt, duration, size) -> str | None:
    key = settings.key("runway")
    if not key:
        return None
    headers = {"Authorization": f"Bearer {key}", "X-Runway-Version": "2024-11-06",
               "Content-Type": "application/json"}
    try:
        data_uri = _data_uri(image_path)
        ratio = "768:1280" if size[1] > size[0] else "1280:768"
        body = {"promptImage": data_uri, "promptText": prompt or "",
                "model": "gen3a_turbo", "ratio": ratio,
                "duration": 5 if round(duration) <= 7 else 10}
        with _client(timeout=60, headers=headers) as c:
            r = c.post("https://api.dev.runwayml.com/v1/image_to_video", json=body)
            r.raise_for_status()
            task = r.json()
            task_id = task.get("id")
            if not task_id:
                return None  # response shape unexpected; bail gracefully
            deadline = time.time() + 240
            url = None
            while time.time() < deadline:
                time.sleep(5)
                pr = c.get(f"https://api.dev.runwayml.com/v1/tasks/{task_id}")
                pr.raise_for_status()
                pdata = pr.json()
                st = pdata.get("status")
                if st in ("SUCCEEDED", "succeeded"):
                    url = _find_video_url(pdata.get("output"))
                    break
                if st in ("FAILED", "CANCELLED", "failed"):
                    return None
            if not url:
                return None
    except Exception as e:  # noqa: BLE001
        log.debug("runway request failed: %s", e)
        return None
    return _download(url, out_path)


def _runway_generate(prompt, out_path, duration, size) -> str | None:
    # Runway's text->video flow differs per model/version; treat as unsupported
    # here rather than guess at the request shape.
    return None


# ── dispatch tables ──────────────────────────────────────────────────────
# ── MiniMax H3 (local, via ComfyUI) ──────────────────────────────────────
# H3 runs on this machine's own GPU instead of a hosted API, so it costs nothing
# per second and never leaves the building. It is also far slower than the cloud
# providers on an 8 GB card, which is why it is opt-in rather than first in the
# default priority list. See app/services/comfy_h3.py.
def _h3_animate(image_path: str, out_path: str, prompt: str, duration: float, size) -> str | None:
    from ..services import comfy_h3
    return comfy_h3.animate(image_path, out_path, prompt, duration, size)


def _h3_generate(prompt: str, out_path: str, duration: float, size) -> str | None:
    from ..services import comfy_h3
    return comfy_h3.text_to_video(prompt, out_path, duration, size)


def _h3_ready() -> bool:
    """Cheap enough to call on every availability check: it only reads settings."""
    try:
        from ..services import comfy_h3
        return comfy_h3.enabled()
    except Exception:  # noqa: BLE001
        return False


_ANIMATE = {"fal": _fal_animate, "replicate": _replicate_animate, "runway": _runway_animate,
            "minimax_h3": _h3_animate}
_GENERATE = {"fal": _fal_generate, "replicate": _replicate_generate, "runway": _runway_generate,
             "minimax_h3": _h3_generate}


_DEFAULT_PRIORITY = ["fal", "replicate", "runway", "minimax_h3"]


def _priority() -> list[str]:
    pri = settings.get("ai_video_priority", _DEFAULT_PRIORITY)
    pri = list(pri) if isinstance(pri, (list, tuple)) else list(_DEFAULT_PRIORITY)
    # A local backend that is switched on should still be reachable even if an
    # older settings file predates it and never lists it.
    if "minimax_h3" not in pri and _h3_ready():
        pri.append("minimax_h3")
    return pri


# ── public API ───────────────────────────────────────────────────────────
def available() -> bool:
    if not settings.get("ai_video_enabled", True):
        return False
    # A local model needs no key, so key presence is no longer the whole test.
    if _h3_ready():
        return True
    return bool(settings.key("fal") or settings.key("replicate") or settings.key("runway"))


def animate(image_path: str, out_path: str, *, prompt: str = "", duration: float = 5.0,
            seed: int = 0, size: tuple[int, int] = (1920, 1080)) -> str | None:
    """Image->video: feed a generated still into a video model so motion clips
    keep the channel's look. Cascades providers; first success wins. None if
    unavailable or every provider fails."""
    if not available():
        return None
    for name in _priority():
        fn = _ANIMATE.get(name)
        if not fn:
            continue
        try:
            res = fn(image_path, out_path, prompt, duration, size)
        except Exception as e:  # noqa: BLE001 — belt-and-braces; must never raise
            log.debug("ai_video animate via %s raised: %s", name, e)
            res = None
        if res:
            log.info("ai_video animate via %s -> %s", name, res)
            return res
    return None


def generate_video(prompt: str, out_path: str, *, duration: float = 5.0, seed: int = 0,
                   size: tuple[int, int] = (1920, 1080)) -> str | None:
    """Text->video, same provider cascade as animate(). None if unavailable."""
    if not available():
        return None
    for name in _priority():
        fn = _GENERATE.get(name)
        if not fn:
            continue
        try:
            res = fn(prompt, out_path, duration, size)
        except Exception as e:  # noqa: BLE001
            log.debug("ai_video generate via %s raised: %s", name, e)
            res = None
        if res:
            log.info("ai_video generate via %s -> %s", name, res)
            return res
    return None


def reference_available() -> bool:
    """True if fal (the Reference-to-Video host) is configured."""
    return bool(settings.get("ai_video_enabled", True)) and bool(settings.key("fal"))


def reference_to_video(refs: list[str], out_path: str, *, prompt: str = "", duration: float = 5.0,
                       seed: int = 0, size: tuple[int, int] = (1920, 1080)) -> str | None:
    """All-in-one consistent animation: Vidu Reference-to-Video on fal. The
    character(s) in `refs` stay consistent AND move in a SINGLE call, so one locked
    cast sheet animates every scene. None if unavailable or on failure."""
    if not reference_available():
        return None
    from pathlib import Path as _P
    urls = [_data_uri(r) for r in (refs or []) if r and _P(r).exists()]
    if not urls:
        return None
    model = settings.get("fal_reference_video_model", "fal-ai/vidu/q1/reference-to-video")
    body = {"reference_image_urls": urls, "prompt": prompt,
            "aspect_ratio": "9:16" if size[1] > size[0] else "16:9",
            "duration": "5" if round(duration) <= 7 else "8"}
    return _fal(body, model, out_path)


def estimate_cost(seconds: float) -> float:
    """Rough USD estimate for `seconds` of generated video on the active first
    provider (fal Kling turbo ~$0.07/s, replicate ~$0.05/s, runway ~$0.05/s).
    Best-effort only."""
    rates = {"fal": 0.07, "replicate": 0.05, "runway": 0.05, "minimax_h3": 0.0}
    for name in _priority():
        if name == "minimax_h3" and _h3_ready():
            return 0.0                      # runs on our own GPU
        if settings.key(name):
            return round(max(0.0, float(seconds)) * rates.get(name, 0.06), 4)
    return 0.0
