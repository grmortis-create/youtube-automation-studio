"""Platform-adapter contract + the graceful *manual export* fallback.

Every social platform (YouTube / TikTok / Instagram / Facebook) is wrapped by a
small :class:`PlatformAdapter` subclass that exposes a single, uniform surface
to the rest of the studio:

    adapter.auth_status()               -> is this platform connected?
    adapter.publish(post, media_path)   -> push (or schedule, or bundle) a post
    adapter.fetch_metrics(post)         -> pull post-level analytics

The whole point of this layer is that the app **works completely offline**: when
a platform has no API token configured, :func:`manual_export` copies the media
plus a ``caption.txt`` and ``meta.json`` into ``EXPORTS_DIR/<platform>/post_<id>/``
so a human can upload it by hand — and ``publish()`` returns a clean
``manual_ready`` result instead of raising.

ROBUSTNESS CONTRACT (enforced by every subclass):
  * ``publish()`` must NEVER raise. Any error / missing credential / missing
    ``httpx`` degrades to :func:`manual_export` or a ``{'status':'failed', ...}``
    dict.
  * ``fetch_metrics()`` returns ``{}`` on any failure.
  * ``auth_status()`` never raises.

These are synchronous/BLOCKING helpers (they do network I/O). Async callers
should wrap them with ``asyncio.to_thread(...)`` just like the youtube service.
"""
from __future__ import annotations

import json
import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from ...config import EXPORTS_DIR

log = logging.getLogger("platforms")

# Canonical metric keys an adapter may populate. ``fetch_metrics`` is free to
# return any subset (plus a ``raw`` blob); the SocialMetric row consumes these.
METRIC_KEYS = (
    "views", "likes", "comments", "shares", "saves", "reach", "impressions",
    "watch_time_sec", "avg_watch_sec", "followers_gained",
)


class PlatformAdapter:
    """Abstract base class for a single social platform.

    Subclasses set :attr:`platform` and :attr:`capabilities` and implement
    :meth:`auth_status`, :meth:`publish` and :meth:`fetch_metrics`.
    """

    #: platform slug, e.g. "youtube" | "tiktok" | "instagram" | "facebook".
    platform: str = ""

    #: what this platform can do natively (used by the UI/scheduler to decide
    #: whether to schedule client-side or hand the schedule to the platform).
    capabilities: dict[str, bool] = {
        "direct_publish": False,   # can we push bytes via API right now?
        "native_schedule": False,  # does the platform accept a future publish time?
        "drafts": False,           # can we leave it as an editable draft?
    }

    # -- introspection ----------------------------------------------------
    def auth_status(self) -> dict[str, Any]:
        """Return connection status; must never raise.

        Shape::

            {"connected": bool,
             "mode": "api" | "manual",
             "reason": str,
             "handle": str}
        """
        return {"connected": False, "mode": "manual",
                "reason": "not implemented", "handle": ""}

    # -- publishing -------------------------------------------------------
    def publish(self, post, media_path: str) -> dict[str, Any]:
        """Publish (or schedule, or manually bundle) ``post``; must never raise.

        Returns::

            {"external_id": str,
             "permalink": str,
             "status": "published" | "scheduled" | "manual_ready" | "failed",
             "mode": "api" | "manual",
             "detail": str}
        """
        return manual_export(self.platform, post, media_path)

    # -- analytics --------------------------------------------------------
    def fetch_metrics(self, post) -> dict[str, Any]:
        """Return a metrics dict (subset of :data:`METRIC_KEYS` + ``raw``).

        Returns ``{}`` on any failure or when unsupported.
        """
        return {}


# ── shared helpers ──────────────────────────────────────────────────────────
def manual_export(platform: str, post, media_path: str) -> dict[str, Any]:
    """Bundle a post for manual upload — the universal no-token fallback.

    Copies ``media_path`` and writes ``caption.txt`` + ``meta.json`` into
    ``EXPORTS_DIR/<platform>/post_<id>/`` so a human can drag-and-drop it into
    the platform's native uploader. Returns a ``manual_ready`` result. Never
    raises: if even the copy fails, it still returns a ``manual_ready`` dict
    pointing at the (best-effort) folder so ``publish`` stays total.
    """
    pid = getattr(post, "id", None) or "new"
    folder = Path(EXPORTS_DIR) / str(platform or "unknown") / f"post_{pid}"
    detail = "no API token — bundled for manual upload"
    try:
        folder.mkdir(parents=True, exist_ok=True)

        # 1) copy the media alongside the metadata (keep the original suffix).
        src = Path(media_path) if media_path else None
        if src and src.exists():
            try:
                shutil.copy2(str(src), str(folder / f"media{src.suffix or '.mp4'}"))
            except Exception as e:  # noqa: BLE001
                log.warning("manual_export: media copy failed (%s)", e)

        # 2) human-readable caption bundle (title + caption + hashtags).
        caption_txt = _caption_text(post)
        (folder / "caption.txt").write_text(caption_txt, encoding="utf-8")

        # 3) machine-readable metadata for re-import / auditing.
        (folder / "meta.json").write_text(
            json.dumps(_post_meta(post, media_path), indent=2, default=str),
            encoding="utf-8",
        )
    except Exception as e:  # noqa: BLE001 — must still return a clean result
        log.warning("manual_export bundle failed for %s post %s: %s",
                    platform, pid, e)

    return {
        "external_id": "",
        "permalink": str(folder),
        "status": "manual_ready",
        "mode": "manual",
        "detail": detail,
    }


def _caption_text(post) -> str:
    """Compose the ``caption.txt`` body: title, caption then a hashtag line."""
    title = (getattr(post, "title", "") or "").strip()
    caption = (getattr(post, "caption", "") or "").strip()
    tags = getattr(post, "hashtags", None) or []
    tag_line = " ".join(_as_hashtag(t) for t in tags if t)

    parts: list[str] = []
    if title:
        parts.append(title)
    if caption:
        parts.append(caption)
    if tag_line:
        parts.append(tag_line)
    return "\n\n".join(parts).strip() + "\n"


def _post_meta(post, media_path: str) -> dict[str, Any]:
    """A JSON-serialisable snapshot of the post for the manual bundle."""
    return {
        "post_id": getattr(post, "id", None),
        "platform": getattr(post, "platform", ""),
        "clip_id": getattr(post, "clip_id", None),
        "video_id": getattr(post, "video_id", None),
        "account_id": getattr(post, "account_id", None),
        "title": getattr(post, "title", ""),
        "caption": getattr(post, "caption", ""),
        "hashtags": list(getattr(post, "hashtags", None) or []),
        "media_path": media_path,
        "scheduled_at": getattr(post, "scheduled_at", None),
        "variant_group": getattr(post, "variant_group", ""),
        "variant_label": getattr(post, "variant_label", ""),
        "meta": dict(getattr(post, "meta", None) or {}),
        "exported_at": datetime.utcnow().isoformat() + "Z",
    }


def _as_hashtag(tag: str) -> str:
    """Normalise a tag to ``#word`` form (strip spaces, ensure a single #)."""
    t = str(tag or "").strip().lstrip("#").replace(" ", "")
    return f"#{t}" if t else ""


def build_caption(post) -> str:
    """Public helper: caption + hashtag line for real-API callers.

    Adapters that post via API use this to build the single caption string the
    platform expects (TikTok ``title``, IG/FB ``caption``/``description``).
    """
    caption = (getattr(post, "caption", "") or getattr(post, "title", "") or "").strip()
    tags = getattr(post, "hashtags", None) or []
    tag_line = " ".join(_as_hashtag(t) for t in tags if t)
    if tag_line:
        return (caption + "\n\n" + tag_line).strip()
    return caption
