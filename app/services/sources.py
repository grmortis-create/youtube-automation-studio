"""Download any public video URL into the studio, keeping the creator credit.

YouTube (videos, Shorts, live VODs), Twitch and Kick clips/VODs, TikTok, Reddit,
X, Instagram (where yt-dlp can reach them without a login)… one function,
:func:`fetch`, drives yt-dlp and writes a small metadata sidecar next to the file:

    <file>.mp4
    <file>.mp4.info.json   ← title, creator, url, views, license, …

The sidecar is what lets every later step — the clip finder, the title writer,
the remix credit line — say where the footage came from.

Two destinations:
  * ``UPLOADS_DIR`` — long sources you hand the studio to cut clips FROM
    (they appear in the Clip Studio source list automatically);
  * ``FOUND_DIR``   — short clips the hunter keeps for remixing.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from ..config import FOUND_DIR, UPLOADS_DIR, settings
from . import ffmpeg

log = logging.getLogger("sources")

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")

# Fields worth keeping from yt-dlp's (huge) info dict.
_KEEP = ("id", "title", "description", "uploader", "uploader_id", "uploader_url",
         "channel", "channel_id", "channel_url", "creator", "webpage_url", "extractor",
         "extractor_key", "duration", "view_count", "like_count", "comment_count",
         "upload_date", "timestamp", "release_timestamp", "thumbnail", "license", "tags",
         "categories", "width", "height", "fps", "language", "was_live", "live_status",
         "age_limit", "availability")


class FetchError(RuntimeError):
    pass


class _YdlLog:
    """yt-dlp prints errors and deprecation notes to stderr even when quiet; route
    them to our logger instead (the caller gets the error as an exception)."""

    def debug(self, msg: str) -> None:
        pass

    info = debug

    def warning(self, msg: str) -> None:
        log.debug("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        log.debug("yt-dlp: %s", msg)


def ydl_opts(**extra: Any) -> dict[str, Any]:
    """Shared yt-dlp options (quiet, bundled ffmpeg, JS runtime) + ``extra``."""
    return {**_ydl_base(), **extra}


def _ydl_base(quiet: bool = True) -> dict[str, Any]:
    return {
        "logger": _YdlLog(),
        "quiet": quiet,
        "no_warnings": quiet,
        "noprogress": quiet,
        "noplaylist": True,
        "retries": 3,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "ffmpeg_location": ffmpeg.FFMPEG,
        # YouTube's player challenges need a JS runtime; node is installed here.
        "js_runtimes": {"deno": {}, "node": {}},
        "consoletitle": False,
    }


def _trim_info(info: dict) -> dict:
    out = {k: info.get(k) for k in _KEEP if info.get(k) not in (None, "", [])}
    out["platform"] = platform_of(info.get("webpage_url") or "", info.get("extractor_key") or "")
    if out["platform"] in ("twitch", "kick"):
        # On a Twitch/Kick CLIP the "uploader" is the viewer who pressed clip;
        # the person on screen — the one to credit — is the channel.
        out["creator"] = (info.get("channel") or info.get("creator") or info.get("uploader")
                          or info.get("uploader_id") or "")
        out["creator_url"] = info.get("channel_url") or info.get("uploader_url") or ""
        if info.get("uploader") and info.get("uploader") != out["creator"]:
            out["clipped_by"] = info.get("uploader")
    else:
        out["creator"] = (info.get("uploader") or info.get("channel") or info.get("creator")
                          or info.get("uploader_id") or "")
        out["creator_url"] = info.get("uploader_url") or info.get("channel_url") or ""
    if out.get("description"):
        out["description"] = str(out["description"])[:4000]
    return out


def platform_of(url: str, extractor: str = "") -> str:
    u = (url or "").lower()
    e = (extractor or "").lower()
    for key, names in (("youtube", ("youtube.com", "youtu.be")), ("tiktok", ("tiktok.com",)),
                       ("twitch", ("twitch.tv",)), ("kick", ("kick.com",)),
                       ("reddit", ("reddit.com", "redd.it")), ("x", ("twitter.com", "x.com")),
                       ("instagram", ("instagram.com",)), ("facebook", ("facebook.com", "fb.watch")),
                       ("streamable", ("streamable.com",))):
        if any(n in u for n in names) or key in e:
            return key
    return e or "web"


def probe(url: str) -> dict:
    """Metadata only (no download). Raises :class:`FetchError` with yt-dlp's reason."""
    import yt_dlp
    opts = {**_ydl_base(), "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        raise FetchError(_clean_err(e)) from e
    if not info:
        raise FetchError("no video found at that link")
    if info.get("_type") == "playlist":
        entries = [x for x in (info.get("entries") or []) if x]
        if not entries:
            raise FetchError("that link is a playlist with no playable entries")
        info = entries[0]
    return _trim_info(info)


def fetch(url: str, *, dest: str = "uploads", max_height: int | None = None,
          max_duration: float | None = None, emit: Callable | None = None) -> dict:
    """Download ``url`` and return ``{"path", "info"}``.

    ``dest`` is ``"uploads"`` (cut clips from it later) or ``"found"`` (a short
    clip kept by the hunter). An existing download of the same video is reused.
    ``max_duration`` refuses (before downloading) anything longer.
    """
    import yt_dlp
    folder = UPLOADS_DIR if dest == "uploads" else FOUND_DIR
    folder.mkdir(parents=True, exist_ok=True)
    h = int(max_height or settings.get("source_max_height", 1080) or 1080)

    info = probe(url)
    if max_duration and (info.get("duration") or 0) > max_duration:
        raise FetchError(f"video is {int(info['duration'])}s — longer than the {int(max_duration)}s limit")
    if info.get("live_status") in ("is_live", "is_upcoming"):
        raise FetchError("that stream is live right now — use the Live clipper for live streams")

    stem = _SAFE.sub("_", f"{info.get('platform', 'web')}_{info.get('id') or int(time.time())}")[:80]
    existing = next((p for p in folder.glob(stem + ".*")
                     if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")), None)
    if existing and existing.stat().st_size > 0:
        _write_sidecar(existing, info, url)
        return {"path": str(existing), "info": info, "reused": True}

    last = [0.0]

    def hook(d: dict) -> None:
        if not emit or d.get("status") != "downloading":
            return
        now = time.time()
        if now - last[0] < 2.0:
            return
        last[0] = now
        pct = (d.get("_percent_str") or "").strip()
        speed = (d.get("_speed_str") or "").strip()
        emit(level="info", stage="download", message=f"Downloading… {pct} {speed}".strip())

    opts = {
        **_ydl_base(),
        "outtmpl": str(folder / (stem + ".%(ext)s")),
        # mp4/h264 first: it plays in the browser editor and cuts without surprises.
        "format": (f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/"
                   f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/"
                   f"bv*[height<={h}]+ba/b[height<={h}]/b"),
        "merge_output_format": "mp4",
        "progress_hooks": [hook],
        "concurrent_fragment_downloads": 4,
        "overwrites": False,
    }
    if emit:
        emit(level="info", stage="download",
             message=f"Downloading “{(info.get('title') or url)[:80]}” from {info.get('platform')}…")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as e:  # noqa: BLE001
        raise FetchError(_clean_err(e)) from e

    path = next((p for p in folder.glob(stem + ".*")
                 if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov")
                 and not p.name.endswith(".part")), None)
    if not path or path.stat().st_size == 0:
        raise FetchError("download finished but no video file was written")
    if path.suffix.lower() != ".mp4":
        path = _to_mp4(path)
    _write_sidecar(path, info, url)
    if emit:
        mb = path.stat().st_size / 1e6
        emit(level="success", stage="download", message=f"Downloaded {path.name} ({mb:.0f} MB)")
    return {"path": str(path), "info": info, "reused": False}


def _to_mp4(path: Path) -> Path:
    """Remux (or, if the codecs refuse, re-encode) a .webm/.mkv into .mp4."""
    out = path.with_suffix(".mp4")
    try:
        ffmpeg.run(["-i", str(path), "-c", "copy", "-movflags", "+faststart", str(out)])
    except ffmpeg.FFmpegError:
        ffmpeg.run(["-i", str(path), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
    try:
        path.unlink()
    except OSError:
        pass
    return out


def _write_sidecar(path: Path, info: dict, url: str) -> None:
    data = {**info, "source_url": url, "local_path": str(path),
            "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        Path(str(path) + ".info.json").write_text(json.dumps(data, indent=1, default=str), "utf-8")
    except Exception as e:  # noqa: BLE001
        log.debug("sidecar write failed: %s", e)


def sidecar(path: str) -> dict:
    """The metadata saved next to a downloaded file ({} for files without one)."""
    f = Path(str(path) + ".info.json")
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def credit_line(info: dict) -> str:
    """Short on-screen / caption credit, e.g. '🎥 @kaicenat on Twitch'."""
    who = (info.get("creator") or info.get("uploader") or "").strip()
    plat = (info.get("platform") or "").strip()
    if not who:
        return ""
    handle = who if who.startswith("@") or " " in who else "@" + who
    names = {"youtube": "YouTube", "tiktok": "TikTok", "twitch": "Twitch", "kick": "Kick",
             "reddit": "Reddit", "x": "X", "instagram": "Instagram", "facebook": "Facebook"}
    return f"🎥 {handle}" + (f" on {names[plat]}" if plat in names else "")


def _clean_err(e: Exception) -> str:
    msg = str(e)
    msg = re.sub(r"\x1b\[[0-9;]*m", "", msg)          # strip terminal colours
    msg = msg.replace("ERROR: ", "").strip()
    return msg[:400] or e.__class__.__name__
