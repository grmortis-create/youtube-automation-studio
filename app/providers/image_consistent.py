"""Character-CONSISTENCY image layer for kids animation (Google "Nano Banana").

The make-or-break feature for a faceless kids cartoon channel is that the SAME
characters look identical in every single scene — same faces, colours,
proportions and outfits. Plain text-to-image redraws the cast from scratch each
time, so the hero drifts from scene to scene. Google's "Nano Banana" (Gemini
2.5 Flash Image) fixes this: it accepts REFERENCE images alongside the prompt
and keeps those characters consistent in the new render.

Intended use:
  1. Generate a "character sheet" ONCE with no refs:
        sheet = generate("Three friends: a red fox kid, ... full body line-up",
                         "data/assets/cast_sheet.png")
  2. Pass that sheet on EVERY scene so the cast stays identical:
        generate("The fox waves hello in a sunny meadow",
                 "data/assets/scene_01.png", refs=[sheet])

Free-first & graceful: uses the user's EXISTING Gemini key (no new signup). With
no key configured every function returns None and the pipeline falls back to its
other image providers. These functions NEVER raise — any error becomes None.
"""
from __future__ import annotations

import base64
import logging
from pathlib import Path

import httpx

from ..config import settings

log = logging.getLogger("image_consistent")
_UA = "YT-Automation-Studio/1.0"
_MIN_BYTES = 2000

# Appended to the caller's prompt to lock the channel's look & keep refs faithful.
_STYLE_SUFFIX = (
    " Keep any provided reference characters EXACTLY consistent (same faces, "
    "colors, proportions, outfits). Bright 2D cartoon, wholesome, child-friendly, "
    "no text, no watermark."
)

# Minimal extension -> MIME map for reference images (default image/png).
_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _mime_for(path: str) -> str:
    return _MIME.get(Path(path).suffix.lower(), "image/png")


def _ref_part(path: str) -> dict | None:
    """Build an inline_data part for a reference image; None if unreadable."""
    try:
        data = Path(path).read_bytes()
    except Exception as e:  # noqa: BLE001
        log.debug("reference image read failed (%s): %s", path, e)
        return None
    return {"inline_data": {"mime_type": _mime_for(path),
                            "data": base64.b64encode(data).decode("ascii")}}


def _extract_image(data: dict) -> bytes | None:
    """Walk candidates[0].content.parts and base64-decode the first image part.
    Gemini may use snake_case (inline_data/mime_type) OR camelCase
    (inlineData/mimeType), so read both defensively."""
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except Exception:  # noqa: BLE001 — missing/odd shape
        return None
    for part in parts or []:
        if not isinstance(part, dict):
            continue
        inline = part.get("inline_data") or part.get("inlineData")
        if isinstance(inline, dict) and inline.get("data"):
            try:
                return base64.b64decode(inline["data"])
            except Exception:  # noqa: BLE001
                continue
    return None


# ── public API ───────────────────────────────────────────────────────────
def available() -> bool:
    return bool(settings.key("gemini")) and bool(settings.get("nano_banana_enabled", True))


def generate(prompt: str, out_path: str, *, width: int = 1920, height: int = 1080,
             seed: int = 0, refs: list[str] | None = None) -> str | None:
    """Generate a child-friendly cartoon image, optionally locked to reference
    characters in `refs`, and save it to `out_path`. Returns the path or None.

    Note: exact output width/height isn't directly controllable via this API; we
    steer the look through the prompt and the downstream renderer scales/crops
    the result to the target resolution.
    """
    key = settings.key("gemini")
    if not key or not available():
        return None
    model = settings.get("nano_banana_model", "gemini-2.5-flash-image")
    # key in a header: a URL ends up in every error message (and so in the logs)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    parts: list[dict] = [{"text": (prompt or "") + _STYLE_SUFFIX}]
    for ref in (refs or []):
        if ref and Path(ref).exists():
            part = _ref_part(ref)
            if part:
                parts.append(part)

    body = {"contents": [{"parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"]}}

    try:
        with httpx.Client(timeout=120, follow_redirects=True,
                          headers={"User-Agent": _UA, "x-goog-api-key": key}) as c:
            r = c.post(url, json=body)
            r.raise_for_status()
            data = r.json()
    except Exception as e:  # noqa: BLE001
        log.debug("nano_banana request failed: %s", e)
        return None

    img = _extract_image(data)
    if not img or len(img) <= _MIN_BYTES:
        log.debug("nano_banana returned no usable image (%d bytes)",
                  len(img) if img else 0)
        return None
    try:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        Path(out_path).write_bytes(img)
    except Exception as e:  # noqa: BLE001
        log.debug("nano_banana write failed: %s", e)
        return None
    log.info("nano_banana image -> %s (%d refs)", out_path, len(refs or []))
    return out_path


def estimate_cost(n_images: float) -> float:
    """Rough USD estimate — Gemini 2.5 Flash Image is ~$0.039 per image."""
    return round(max(0.0, float(n_images)) * 0.039, 4)
