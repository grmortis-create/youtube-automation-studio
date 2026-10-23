"""YouTube adapter — thin wrapper over ``app.services.youtube``.

Publishing goes through the existing OAuth'd YouTube Data API v3
``videos.insert`` (resumable upload) via :func:`app.services.youtube.upload_video`.
Native scheduling is supported: when ``post.scheduled_at`` is set we pass it as
``publish_at`` so YouTube uploads the video *private* with ``status.publishAt``
and auto-publishes it at that time.

Everything is wrapped so a failure (not connected, upload error, missing google
libs) degrades to ``manual_export`` — publishing never raises.
"""
from __future__ import annotations

import logging
from typing import Any

from .. import youtube as yt_service
from .base import PlatformAdapter, manual_export

log = logging.getLogger("platforms.youtube")


class YouTubeAdapter(PlatformAdapter):
    """Adapter for YouTube (Shorts/long-form) via the studio's youtube service."""

    platform = "youtube"
    capabilities = {"direct_publish": True, "native_schedule": True, "drafts": True}

    def auth_status(self) -> dict[str, Any]:
        """Map ``youtube.auth_status()`` onto the uniform adapter shape."""
        try:
            st = yt_service.auth_status()
        except Exception as e:  # noqa: BLE001 — never raise
            return {"connected": False, "mode": "manual",
                    "reason": f"youtube status error: {e}", "handle": ""}
        connected = bool(st.get("authorized"))
        channel = st.get("channel") or {}
        handle = (channel.get("title") or "") if isinstance(channel, dict) else ""
        return {
            "connected": connected,
            "mode": "api" if connected else "manual",
            "reason": st.get("reason", ""),
            "handle": handle,
        }

    def publish(self, post, media_path: str) -> dict[str, Any]:
        """Upload via ``youtube.upload_video`` (resumable ``videos.insert``).

        * ``privacy`` comes from ``post.meta['privacy']`` (default ``public``).
        * If ``post.scheduled_at`` is set it becomes ``publish_at`` (native
          scheduling → status ``scheduled``); otherwise the video is published
          immediately with the requested privacy.
        * On any failure we fall back to :func:`manual_export`.
        """
        meta = dict(getattr(post, "meta", None) or {})
        privacy = str(meta.get("privacy", "public") or "public")
        scheduled_at = getattr(post, "scheduled_at", None)

        # description = caption (+ its hashtags); tags = the researched search
        # phrases in meta['tags'] when present, else the hashtags without '#'.
        description = (getattr(post, "caption", "") or "").strip()
        raw_tags = getattr(post, "hashtags", None) or []
        if meta.get("tags"):
            tags = [str(t).strip() for t in meta["tags"] if str(t).strip()]
            missing = [h for h in raw_tags if h and h.lower() not in description.lower()]
            if missing:
                description = (description + "\n\n" + " ".join(missing)).strip()
        else:
            tags = [str(t).lstrip("#").strip() for t in raw_tags if t]
        title = (getattr(post, "title", "") or "").strip() or "Untitled"
        thumb = meta.get("thumbnail_path") or None

        try:
            # A quick auth gate so we bundle for manual upload rather than
            # attempting an upload that will certainly fail unconnected.
            status = yt_service.auth_status()
            if not status.get("authorized"):
                res = manual_export(self.platform, post, media_path)
                res["detail"] = ("YouTube not connected — bundled for manual "
                                 "upload (run scripts/auth_youtube.py)")
                return res

            result = yt_service.upload_video(
                media_path,
                title=title,
                description=description,
                tags=tags,
                privacy=privacy,
                thumbnail_path=thumb,
                publish_at=scheduled_at,
            )
            video_id = result.get("video_id", "")
            url = result.get("url", "")
            if scheduled_at is not None:
                return {"external_id": video_id, "permalink": url,
                        "status": "scheduled", "mode": "api",
                        "detail": f"scheduled for {scheduled_at}"}
            return {"external_id": video_id, "permalink": url,
                    "status": "published", "mode": "api",
                    "detail": f"uploaded ({privacy})"}
        except Exception as e:  # noqa: BLE001 — degrade, never raise
            log.warning("youtube publish failed for post %s: %s",
                        getattr(post, "id", "?"), e)
            res = manual_export(self.platform, post, media_path)
            res["detail"] = f"YouTube upload failed ({e}); bundled for manual upload"
            return res

    def fetch_metrics(self, post) -> dict[str, Any]:
        """Pull per-video stats via ``youtube.fetch_video_stats`` and map them
        onto the platform-agnostic metric keys. Returns ``{}`` on any failure.
        """
        vid = (getattr(post, "external_id", "") or "").strip()
        if not vid:
            return {}
        try:
            s = yt_service.fetch_video_stats(vid)
        except Exception as e:  # noqa: BLE001
            log.warning("youtube metrics failed for %s: %s", vid, e)
            return {}
        watch_min = s.get("watch_time_minutes", 0.0) or 0.0
        return {
            "views": int(s.get("views", 0) or 0),
            "likes": int(s.get("likes", 0) or 0),
            "comments": int(s.get("comments", 0) or 0),
            "shares": int(s.get("shares", 0) or 0),
            "impressions": int(s.get("impressions", 0) or 0),
            "watch_time_sec": float(watch_min) * 60.0,
            "avg_watch_sec": float(s.get("avg_view_duration_sec", 0.0) or 0.0),
            "followers_gained": int(s.get("subscribers_gained", 0) or 0),
            "raw": s.get("raw", {}) or {},
        }
