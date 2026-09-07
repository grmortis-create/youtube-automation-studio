"""Facebook adapter — Page Reels 3-phase resumable upload.

Flow when a Facebook/Meta token + ``page_id`` are present:

  1. **start**  ``POST {graph}/v25.0/{page-id}/video_reels`` with
     ``upload_phase=start`` → returns a ``video_id`` + an ``upload_url`` on
     ``rupload.facebook.com``.
  2. **transfer**  ``POST {upload_url}`` sending the raw bytes with headers
     ``Authorization: OAuth {page-token}``, ``offset: 0`` and
     ``file_size: <bytes>``.
  3. **finish**  ``POST {graph}/v25.0/{page-id}/video_reels`` with
     ``upload_phase=finish`` and ``video_state=PUBLISHED`` — or, when
     ``post.scheduled_at`` is set (and ≥10 min out), ``video_state=SCHEDULED``
     plus ``scheduled_publish_time`` as a **Unix timestamp**.

Requirements baked in: a Page + a Page access token (with ``pages_manage_posts``
and the ``CREATE_CONTENT`` task) supplied as ``post.meta['page_access_token']``
or the account's token; ``page_id`` from ``post.meta`` / account settings.
Reel ≤ 1GB, 9:16. Any error / missing httpx → manual_export or failed. Token
resolves ``facebook`` then ``meta``; a page-specific token in meta wins.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
from typing import Any, Optional

from ...config import settings
from .base import PlatformAdapter, build_caption, manual_export

log = logging.getLogger("platforms.facebook")

_GRAPH = "https://graph.facebook.com/v25.0"
_RUPLOAD = "https://rupload.facebook.com/video-upload/v25.0"
# Facebook requires scheduled posts to be at least ~10 minutes in the future.
_MIN_SCHEDULE_LEAD = _dt.timedelta(minutes=10)


def _user_token() -> Optional[str]:
    """User/app-level token fallback (page token in meta is preferred)."""
    return settings.key("facebook") or settings.key("meta")


class FacebookAdapter(PlatformAdapter):
    """Adapter for Facebook Page Reels via the 3-phase video_reels API."""

    platform = "facebook"
    capabilities = {"direct_publish": True, "native_schedule": True, "drafts": True}

    # -- status -----------------------------------------------------------
    def auth_status(self) -> dict[str, Any]:
        """Connected iff a token + a ``page_id`` (settings) are configured."""
        token = _user_token()
        page_id = self._page_id(None)
        if not token and not self._page_token(None):
            return {"connected": False, "mode": "manual",
                    "reason": "no Facebook/Meta token — set keys.facebook or keys.meta",
                    "handle": ""}
        if not page_id:
            return {"connected": False, "mode": "manual",
                    "reason": "token present but no page_id in settings",
                    "handle": ""}
        return {"connected": True, "mode": "api",
                "reason": "token + page_id present", "handle": str(page_id)}

    def _page_id(self, post) -> str:
        """Resolve the target Page id from post.meta then settings."""
        if post is not None:
            meta = dict(getattr(post, "meta", None) or {})
            v = meta.get("page_id") or meta.get("facebook_page_id")
            if v:
                return str(v)
        return str(settings.get("page_id", "") or "")

    def _page_token(self, post) -> Optional[str]:
        """A Page access token supplied per-post wins over the user token."""
        if post is not None:
            meta = dict(getattr(post, "meta", None) or {})
            v = meta.get("page_access_token") or meta.get("page_token")
            if v:
                return str(v)
        v = settings.get("page_access_token", "") or ""
        return str(v) or None

    # -- publish ----------------------------------------------------------
    def publish(self, post, media_path: str) -> dict[str, Any]:
        """Run the 3-phase Reel upload; degrade to manual on any issue."""
        token = self._page_token(post) or _user_token()
        page_id = self._page_id(post)
        if not token:
            return manual_export(self.platform, post, media_path)
        if not page_id:
            res = manual_export(self.platform, post, media_path)
            res["detail"] = "no page_id — bundled for manual upload"
            return res

        try:
            import httpx  # noqa: F401
        except Exception:  # noqa: BLE001
            res = manual_export(self.platform, post, media_path)
            res["detail"] = "httpx unavailable — bundled for manual upload"
            return res

        if not media_path or not os.path.exists(media_path):
            return {"external_id": "", "permalink": "", "status": "failed",
                    "mode": "api", "detail": f"media file not found: {media_path}"}

        try:
            return self._publish_reel(post, page_id, token, media_path)
        except Exception as e:  # noqa: BLE001 — never raise
            log.warning("facebook publish failed for post %s: %s",
                        getattr(post, "id", "?"), e)
            res = manual_export(self.platform, post, media_path)
            res["detail"] = f"Facebook API error ({e}); bundled for manual upload"
            return res

    def _publish_reel(self, post, page_id: str, token: str,
                      media_path: str) -> dict[str, Any]:
        import httpx

        size = os.path.getsize(media_path)
        scheduled_ts = self._scheduled_ts(getattr(post, "scheduled_at", None))
        description = build_caption(post)[:2200]

        with httpx.Client(timeout=180.0) as client:
            # 1) START — reserve a video id + get the rupload URL.
            start = client.post(
                f"{_GRAPH}/{page_id}/video_reels",
                data={"upload_phase": "start", "access_token": token},
            )
            start.raise_for_status()
            sj = start.json() or {}
            video_id = sj.get("video_id", "")
            upload_url = sj.get("upload_url") or f"{_RUPLOAD}/{video_id}"
            if not video_id:
                raise RuntimeError(f"start returned no video_id: {start.text[:300]}")

            # 2) TRANSFER — POST the raw bytes to rupload (single-shot at offset 0).
            with open(media_path, "rb") as fh:
                data = fh.read()
            up = client.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {token}",
                    "offset": "0",
                    "file_size": str(size),
                    "Content-Type": "application/octet-stream",
                },
                content=data,
            )
            up.raise_for_status()
            if not (up.json() or {}).get("success", True):
                raise RuntimeError(f"byte transfer not acknowledged: {up.text[:200]}")

            # 3) FINISH — publish now, or schedule when a future time is set.
            finish_data = {
                "upload_phase": "finish",
                "video_id": video_id,
                "description": description,
                "access_token": token,
            }
            if scheduled_ts is not None:
                finish_data["video_state"] = "SCHEDULED"
                finish_data["scheduled_publish_time"] = str(scheduled_ts)
            else:
                finish_data["video_state"] = "PUBLISHED"

            finish = client.post(f"{_GRAPH}/{page_id}/video_reels", data=finish_data)
            finish.raise_for_status()

        permalink = f"https://www.facebook.com/reel/{video_id}"
        if scheduled_ts is not None:
            when = _dt.datetime.utcfromtimestamp(scheduled_ts).isoformat() + "Z"
            return {"external_id": video_id, "permalink": permalink,
                    "status": "scheduled", "mode": "api",
                    "detail": f"scheduled for {when}"}
        return {"external_id": video_id, "permalink": permalink,
                "status": "published", "mode": "api", "detail": "published reel"}

    def _scheduled_ts(self, scheduled_at) -> Optional[int]:
        """Return a Unix timestamp for scheduling, or ``None`` to publish now.

        Enforces Facebook's ≥10-minute lead: a too-soon (or past) time is
        treated as an immediate publish rather than rejected.
        """
        if not scheduled_at:
            return None
        try:
            dt = scheduled_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_dt.timezone.utc)
            now = _dt.datetime.now(_dt.timezone.utc)
            if dt - now < _MIN_SCHEDULE_LEAD:
                return None  # too soon to schedule → publish immediately
            return int(dt.timestamp())
        except Exception:  # noqa: BLE001
            return None

    def fetch_metrics(self, post) -> dict[str, Any]:
        """Pull Reel/video insights via the Graph video node.

        Reads public ``likes/comments/shares`` counts plus ``video_insights``
        (views, reach). Returns ``{}`` on any failure or when unconnected.
        """
        token = self._page_token(post) or _user_token()
        video_id = (getattr(post, "external_id", "") or "").strip()
        if not token or not video_id:
            return {}
        try:
            import httpx
        except Exception:  # noqa: BLE001
            return {}

        out: dict[str, Any] = {}
        raw: dict[str, Any] = {}
        try:
            with httpx.Client(timeout=30.0) as client:
                # counts (likes/comments/shares) via summary=true.
                r = client.get(
                    f"{_GRAPH}/{video_id}",
                    params={
                        "fields": "likes.summary(true),comments.summary(true),"
                                  "views,post_views",
                        "access_token": token,
                    },
                )
                r.raise_for_status()
                j = r.json() or {}
                raw["node"] = j
                out["likes"] = int(((j.get("likes") or {}).get("summary") or {})
                                   .get("total_count", 0) or 0)
                out["comments"] = int(((j.get("comments") or {}).get("summary") or {})
                                      .get("total_count", 0) or 0)
                if j.get("views") is not None:
                    out["views"] = int(j.get("views") or 0)
                elif j.get("post_views") is not None:
                    out["views"] = int(j.get("post_views") or 0)

                # richer video_insights (best-effort; naming varies by asset).
                try:
                    vi = client.get(
                        f"{_GRAPH}/{video_id}/video_insights",
                        params={
                            "metric": "total_video_views,total_video_impressions,"
                                      "total_video_reactions_by_type_total",
                            "access_token": token,
                        },
                    )
                    vi.raise_for_status()
                    rows = (vi.json() or {}).get("data") or []
                    raw["video_insights"] = rows
                    imap: dict[str, Any] = {}
                    for row in rows:
                        try:
                            imap[row.get("name")] = (row.get("values") or [{}])[0].get("value", 0)
                        except Exception:  # noqa: BLE001
                            pass
                    if imap.get("total_video_views") is not None:
                        out["views"] = int(imap.get("total_video_views") or out.get("views", 0))
                    if imap.get("total_video_impressions") is not None:
                        out["impressions"] = int(imap.get("total_video_impressions") or 0)
                        out["reach"] = out["impressions"]
                except Exception as e:  # noqa: BLE001
                    log.debug("facebook video_insights failed (%s)", e)
        except Exception as e:  # noqa: BLE001
            log.warning("facebook metrics failed for %s: %s", video_id, e)
            return {}

        out["raw"] = raw
        return out
