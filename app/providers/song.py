"""AI SONG provider — real music with SUNG vocals from given lyrics, via paid APIs.

Free-first & graceful: every function degrades to None when no key is configured
so the caller can fall back to the free pipeline (TTS-read lyrics + royalty-free
instrumental bed). Nothing here ever raises — every error is swallowed and the
provider is skipped.

Providers, in cascade order (configurable via `song_priority`):
  * ElevenLabs Music  — OFFICIAL API, sung vocals (returns raw mp3 bytes).
  * Stability Stable Audio 2 — OFFICIAL API, INSTRUMENTAL only (no vocals).
  * Suno — community/self-hosted BRIDGE API; endpoints vary by provider and may
    need adjusting for your bridge. Sung vocals, async generate→poll flow.
  * Udio — stub (no stable public API); the cascade simply skips it.

`generate_song()` returns:
  {"path", "duration", "has_vocals", "provider", "aligned"}
where `aligned` is an optional list of {"word","start","end"} word timings if the
API exposes them, else None.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

from ..config import settings

log = logging.getLogger("song")
_UA = "YT-Automation-Studio/1.0"

# Providers that produce SUNG vocals. Stability is instrumental-only.
_VOCAL_PROVIDERS = ("suno", "elevenlabs", "udio")


def available() -> bool:
    """True if ANY supported song provider key is configured."""
    return any(settings.key(p) for p in ("suno", "elevenlabs", "udio", "stability"))


def has_vocals() -> bool:
    """True if a SINGING provider (suno/udio/elevenlabs) key is present."""
    return any(settings.key(p) for p in _VOCAL_PROVIDERS)


def estimate_cost(duration_seconds: float) -> float:
    """Rough USD for the active/most-likely provider (best-effort constant)."""
    priority = settings.get("song_priority", ["suno", "elevenlabs", "udio", "stability"])
    for p in priority:
        if not settings.key(p):
            continue
        if p == "suno":
            return 0.08                                  # ~flat per song
        if p == "elevenlabs":
            return round(0.10 * max(1.0, duration_seconds / 60.0), 4)
        if p == "stability":
            return 0.06
    return 0.0


# ── shared helpers ─────────────────────────────────────────────────────────
def _write_audio(data: bytes, out_path: str) -> bool:
    """Persist mp3 bytes; require a plausible size (> 20000 bytes)."""
    if not data or len(data) < 20000:
        return False
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_bytes(data)
    return True


def _download_to(url: str, out_path: str) -> bool:
    try:
        with httpx.Client(timeout=180, follow_redirects=True,
                          headers={"User-Agent": _UA}) as c:
            r = c.get(url)
            r.raise_for_status()
            return _write_audio(r.content, out_path)
    except Exception as e:  # noqa: BLE001
        log.debug("song download failed: %s", e)
        return False


def _looks_like_audio(resp: httpx.Response) -> bool:
    ct = (resp.headers.get("content-type") or "").lower()
    return "json" not in ct and "text" not in ct


# ── ElevenLabs Music (OFFICIAL) ────────────────────────────────────────────
def _elevenlabs(lyrics: str, style: str, out_path: str, duration_hint: float) -> dict | None:
    key = settings.key("elevenlabs")
    if not key:
        return None
    body = {
        "prompt": f"{style}. Lyrics:\n{lyrics}",
        "music_length_ms": int(min(300000, max(10000, duration_hint * 1000))),
    }
    try:
        with httpx.Client(timeout=300, follow_redirects=True,
                          headers={"xi-api-key": key, "Content-Type": "application/json",
                                   "User-Agent": _UA}) as c:
            r = c.post("https://api.elevenlabs.io/v1/music", json=body)
            r.raise_for_status()
            if not _looks_like_audio(r) or not _write_audio(r.content, out_path):
                return None
    except Exception as e:  # noqa: BLE001
        log.debug("elevenlabs music failed: %s", e)
        return None
    return {"path": out_path, "duration": float(duration_hint), "has_vocals": True,
            "provider": "elevenlabs", "aligned": None}


# ── Stability Stable Audio 2 (OFFICIAL, instrumental) ──────────────────────
def _stability(style: str, out_path: str, duration_hint: float) -> dict | None:
    key = settings.key("stability")
    if not key:
        return None
    dur = int(min(190, max(1, duration_hint)))
    fields = {
        "prompt": f"{style}, wholesome instrumental for children, no vocals",
        "duration": str(dur),
        "output_format": "mp3",
    }
    try:
        with httpx.Client(timeout=300, follow_redirects=True,
                          headers={"Authorization": f"Bearer {key}", "Accept": "audio/*",
                                   "User-Agent": _UA}) as c:
            # `files=` forces multipart/form-data (no actual file uploads, just fields).
            r = c.post("https://api.stability.ai/v2beta/audio/stable-audio-2/text-to-audio",
                       files={k: (None, v) for k, v in fields.items()})
            r.raise_for_status()
            if not _looks_like_audio(r) or not _write_audio(r.content, out_path):
                return None
    except Exception as e:  # noqa: BLE001
        log.debug("stability stable-audio failed: %s", e)
        return None
    return {"path": out_path, "duration": float(dur), "has_vocals": False,
            "provider": "stability", "aligned": None}


# ── Suno via configurable bridge (best-effort) ─────────────────────────────
def _suno_find_audio_url(payload) -> str | None:
    """Defensively pull an audio URL from the many shapes bridges return."""
    if isinstance(payload, dict):
        for k in ("audio_url", "audioUrl", "audio"):
            v = payload.get(k)
            if isinstance(v, str) and v.startswith("http"):
                return v
        for k in ("data", "clips", "items"):
            nested = _suno_find_audio_url(payload.get(k))
            if nested:
                return nested
    elif isinstance(payload, list):
        for item in payload:
            nested = _suno_find_audio_url(item)
            if nested:
                return nested
    return None


def _suno(lyrics: str, style: str, out_path: str, title: str) -> dict | None:
    # NOTE: exact Suno bridge endpoints vary by provider (sunoapi.org, suno-api
    # self-host, etc.) and may need adjusting to match your deployment.
    key = settings.key("suno")
    if not key:
        return None
    base = settings.get("suno_api_base", "https://api.sunoapi.org/api/v1")
    headers = {"Authorization": f"Bearer {key}", "User-Agent": _UA}
    body = {"custom_mode": True, "prompt": lyrics, "style": style,
            "title": title or "Song", "mv": "chirp-v3-5", "make_instrumental": False}
    try:
        with httpx.Client(timeout=60, follow_redirects=True, headers=headers) as c:
            r = c.post(f"{base}/generate", json=body)
            r.raise_for_status()
            ids = _suno_extract_ids(r.json())
            if not ids:
                return None
            audio_url = _suno_poll(c, base, ids)
        if audio_url and _download_to(audio_url, out_path):
            return {"path": out_path, "duration": 0.0, "has_vocals": True,
                    "provider": "suno", "aligned": None}
    except Exception as e:  # noqa: BLE001
        log.debug("suno bridge failed: %s", e)
    return None


def _suno_extract_ids(payload) -> list[str]:
    ids: list[str] = []
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        data = data.get("clips") or data.get("ids") or data.get("id") or data
    for item in (data if isinstance(data, list) else [data]):
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict):
            v = item.get("id") or item.get("clip_id") or item.get("task_id")
            if v:
                ids.append(str(v))
    return ids


def _suno_poll(c: httpx.Client, base: str, ids: list[str]) -> str | None:
    for _ in range(36):                                  # ~180s @ 5s
        for ident in ids:
            for url in (f"{base}/feed/{ident}", f"{base}/get?ids={ident}"):
                try:
                    g = c.get(url)
                    if g.status_code >= 400:
                        continue
                    found = _suno_find_audio_url(g.json())
                    if found:
                        return found
                except Exception:  # noqa: BLE001
                    continue
        time.sleep(5)
    return None


# ── Udio (stub) ────────────────────────────────────────────────────────────
def _udio(*_args, **_kw) -> dict | None:
    # No stable public Udio API yet — skip so the cascade falls through.
    return None


# ── public entry point ─────────────────────────────────────────────────────
def generate_song(lyrics: str, style: str, out_path: str, *, duration_hint: float = 75.0,
                  seed: int = 0, title: str = "") -> dict | None:
    """Generate a song, trying providers in `song_priority`; first audio wins."""
    if not available():
        return None
    priority = settings.get("song_priority", ["suno", "elevenlabs", "udio", "stability"])
    for p in priority:
        try:
            if p == "elevenlabs":
                res = _elevenlabs(lyrics, style, out_path, duration_hint)
            elif p == "stability":
                res = _stability(style, out_path, duration_hint)
            elif p == "suno":
                res = _suno(lyrics, style, out_path, title)
            elif p == "udio":
                res = _udio()
            else:
                continue
        except Exception as e:  # noqa: BLE001 — never let a provider raise out
            log.debug("song provider %s raised: %s", p, e)
            res = None
        if res:
            log.info("song generated via %s -> %s", p, out_path)
            return res
    return None
