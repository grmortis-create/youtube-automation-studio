"""TikTok adapter — Content Posting API (Direct Post, FILE_UPLOAD).

Flow (root ``https://open.tiktokapis.com``) when a token is configured:

  1. ``POST /v2/post/publish/creator_info/query/`` — fetch the creator's
     allowed privacy levels / posting limits (required pre-flight).
  2. ``POST /v2/post/publish/video/init/`` with ``source_info`` of type
     ``FILE_UPLOAD`` — returns a ``publish_id`` + an ``upload_url`` (valid 1h).
  3. Chunked ``PUT`` of the mp4 bytes to that ``upload_url`` (Content-Range /
     Content-Length per RFC).
  4. Poll ``POST /v2/post/publish/status/fetch/`` until the publish reaches a
     terminal state.

Notes / limits baked in:
  * No native scheduling — TikTok has none, so we publish immediately.
  * Unaudited apps are forced to ``SELF_ONLY`` (private); we pick the least
    restrictive privacy the creator_info response allows, honouring an explicit
    ``post.meta['privacy_level']`` when present and permitted.
  * Video ≤ 4GB, mp4/h264. Any error / missing token / missing httpx →
    :func:`manual_export`. Metrics are not exposed by this API → ``{}``.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

from ...config import settings
from .base import PlatformAdapter, build_caption, manual_export

log = logging.getLogger("platforms.tiktok")

_ROOT = "https://open.tiktokapis.com"
_CREATOR_INFO = f"{_ROOT}/v2/post/publish/creator_info/query/"
_INIT = f"{_ROOT}/v2/post/publish/video/init/"
_STATUS = f"{_ROOT}/v2/post/publish/status/fetch/"

# Upload chunk size (10 MiB). TikTok requires all chunks equal except the last.
_CHUNK = 10 * 1024 * 1024
# Preference order for choosing a privacy level from creator_info options.
_PRIVACY_PREF = ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS",
                 "FOLLOWER_OF_CREATOR", "SELF_ONLY"]
_STATUS_TERMINAL_OK = {"PUBLISH_COMPLETE"}
_STATUS_TERMINAL_BAD = {"FAILED", "PUBLISH_FAILED"}


class TikTokAdapter(PlatformAdapter):
    """Adapter for TikTok via the Direct Post Content Posting API."""

    platform = "tiktok"
    capabilities = {"direct_publish": True, "native_schedule": False, "drafts": True}

    # -- status -----------------------------------------------------------
    def auth_status(self) -> dict[str, Any]:
        """Connected iff a ``tiktok`` token exists (no cheap verify endpoint)."""
        token = settings.key("tiktok")
        if not token:
            return {"connected": False, "mode": "manual",
                    "reason": "no TikTok token — set keys.tiktok / YTA_TIKTOK_TOKEN",
                    "handle": ""}
        return {"connected": True, "mode": "api",
                "reason": "token present", "handle": ""}

    # -- publish ----------------------------------------------------------
    def publish(self, post, media_path: str) -> dict[str, Any]:
        """Direct-Post a video; degrade to :func:`manual_export` on any issue."""
        token = settings.key("tiktok")
        if not token:
            return manual_export(self.platform, post, media_path)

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
            return self._direct_post(post, media_path, token)
        except Exception as e:  # noqa: BLE001 — never raise
            log.warning("tiktok publish failed for post %s: %s",
                        getattr(post, "id", "?"), e)
            res = manual_export(self.platform, post, media_path)
            res["detail"] = f"TikTok API error ({e}); bundled for manual upload"
            return res

    def _direct_post(self, post, media_path: str, token: str) -> dict[str, Any]:
        import httpx

        headers = {"Authorization": f"Bearer {token}",
                   "Content-Type": "application/json; charset=UTF-8"}
        meta = dict(getattr(post, "meta", None) or {})
        size = os.path.getsize(media_path)
        chunk_size = min(_CHUNK, size)
        # ceil division; whole-file-in-one-chunk when the file is small.
        total_chunks = max(1, (size + chunk_size - 1) // chunk_size)

        with httpx.Client(timeout=120.0) as client:
            # 1) creator_info → determine an allowed privacy level.
            privacy = self._resolve_privacy(client, headers, meta)

            # 2) init a FILE_UPLOAD Direct Post.
            title = build_caption(post)[:2200]  # TikTok caption budget
            init_body = {
                "post_info": {
                    "title": title,
                    "privacy_level": privacy,
                    "disable_duet": bool(meta.get("disable_duet", False)),
                    "disable_comment": bool(meta.get("disable_comment", False)),
                    "disable_stitch": bool(meta.get("disable_stitch", False)),
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": size,
                    "chunk_size": chunk_size,
                    "total_chunk_count": total_chunks,
                },
            }
            r = client.post(_INIT, headers=headers, json=init_body)
            r.raise_for_status()
            data = (r.json() or {}).get("data") or {}
            publish_id = data.get("publish_id", "")
            upload_url = data.get("upload_url", "")
            if not upload_url or not publish_id:
                raise RuntimeError(f"init returned no upload_url/publish_id: {r.text[:300]}")

            # 3) chunked PUT of the bytes to the returned upload_url.
            self._upload_file(client, upload_url, media_path, size, chunk_size)

            # 4) poll status until terminal (best-effort; short bounded loop).
            final = self._poll_status(client, headers, publish_id)

        permalink = f"https://www.tiktok.com/@me/video/{publish_id}"
        if final in _STATUS_TERMINAL_BAD:
            return {"external_id": publish_id, "permalink": "", "status": "failed",
                    "mode": "api", "detail": f"TikTok publish status={final}"}
        # PROCESSING / DOWNLOADING etc. → treat as published (async on TikTok's side).
        detail = ("published" if final in _STATUS_TERMINAL_OK
                  else f"submitted (status={final or 'pending'})")
        return {"external_id": publish_id, "permalink": permalink,
                "status": "published", "mode": "api",
                "detail": f"{detail} as {privacy}"}

    def _resolve_privacy(self, client, headers, meta: dict) -> str:
        """Query ``creator_info`` and pick an allowed privacy level.

        Honours ``meta['privacy_level']`` when it's in the creator's allowed
        list; otherwise picks the least-restrictive allowed option. Falls back
        to ``SELF_ONLY`` if the query fails (safest for unaudited apps).
        """
        try:
            r = client.post(_CREATOR_INFO, headers=headers, json={})
            r.raise_for_status()
            data = (r.json() or {}).get("data") or {}
            allowed = data.get("privacy_level_options") or []
        except Exception as e:  # noqa: BLE001
            log.warning("tiktok creator_info failed (%s); defaulting SELF_ONLY", e)
            allowed = []

        want = str(meta.get("privacy_level", "") or "").upper()
        if want and (not allowed or want in allowed):
            return want
        for pref in _PRIVACY_PREF:
            if pref in allowed:
                return pref
        return allowed[0] if allowed else "SELF_ONLY"

    def _upload_file(self, client, upload_url: str, media_path: str,
                     size: int, chunk_size: int) -> None:
        """Chunked ``PUT`` upload with Content-Range / Content-Length headers."""
        with open(media_path, "rb") as fh:
            start = 0
            while start < size:
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                end = start + len(chunk) - 1
                put_headers = {
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {start}-{end}/{size}",
                }
                pr = client.put(upload_url, headers=put_headers, content=chunk)
                # 200/201 = complete, 206 = partial-accepted; anything else is fatal.
                if pr.status_code not in (200, 201, 206):
                    raise RuntimeError(
                        f"chunk PUT {start}-{end} failed: {pr.status_code} {pr.text[:200]}")
                start = end + 1

    def _poll_status(self, client, headers, publish_id: str,
                     *, attempts: int = 12) -> Optional[str]:
        """Poll ``status/fetch`` up to ``attempts`` times; return the last status.

        Bounded and self-throttling so it never hangs the caller. Individual
        poll failures are swallowed (returns the last-seen status).
        """
        import time
        status: Optional[str] = None
        for _ in range(attempts):
            try:
                r = client.post(_STATUS, headers=headers,
                                json={"publish_id": publish_id})
                r.raise_for_status()
                data = (r.json() or {}).get("data") or {}
                status = data.get("status")
                if status in _STATUS_TERMINAL_OK or status in _STATUS_TERMINAL_BAD:
                    return status
            except Exception as e:  # noqa: BLE001
                log.debug("tiktok status poll error (%s)", e)
            time.sleep(2.0)
        return status

    def fetch_metrics(self, post) -> dict[str, Any]:
        """The Content Posting API exposes no post analytics → ``{}``."""
        return {}
