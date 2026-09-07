"""Instagram adapter — Graph API Content Publishing (Reels).

Flow (``https://graph.facebook.com/v25.0``) when a Meta/Instagram token +
``ig_user_id`` are present:

  1. ``POST /{ig-user-id}/media`` with ``media_type=REELS`` and a **public**
     ``video_url`` (Instagram fetches the file itself) → returns a creation
     ``id`` (the media *container*, expires 24h).
  2. Poll ``GET /{container-id}?fields=status_code`` until ``FINISHED``.
  3. ``POST /{ig-user-id}/media_publish`` with ``creation_id`` → the live media id.

HARD REQUIREMENT: Instagram will only ingest a video from a hosted, publicly
reachable URL — it cannot accept raw file bytes. So this adapter needs
``post.meta['public_url']``. If that's missing we fall back to
:func:`manual_export` with a clear reason instead of failing.

Also: no scheduling, no drafts, professional (Business/Creator) account only,
reel ≤ 300MB / 9:16 / 3s–15min. Token resolves from ``instagram`` then ``meta``.
Any error / missing httpx → manual_export or ``{'status':'failed'}``.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from ...config import settings
from .base import PlatformAdapter, build_caption, manual_export

log = logging.getLogger("platforms.instagram")

_GRAPH = "https://graph.facebook.com/v25.0"


def _token() -> Optional[str]:
    """Prefer an Instagram-specific token, else the shared Meta Graph token."""
    return settings.key("instagram") or settings.key("meta")


class InstagramAdapter(PlatformAdapter):
    """Adapter for Instagram Reels via the Graph Content Publishing API."""

    platform = "instagram"
    capabilities = {"direct_publish": True, "native_schedule": False, "drafts": False}

    # -- status -----------------------------------------------------------
    def auth_status(self) -> dict[str, Any]:
        """Connected iff a token + an ``ig_user_id`` (settings) are available."""
        token = _token()
        ig_user_id = self._ig_user_id(None)
        if not token:
            return {"connected": False, "mode": "manual",
                    "reason": "no Instagram/Meta token — set keys.instagram or keys.meta",
                    "handle": ""}
        if not ig_user_id:
            return {"connected": False, "mode": "manual",
                    "reason": "token present but no ig_user_id in settings",
                    "handle": ""}
        return {"connected": True, "mode": "api",
                "reason": "token + ig_user_id present", "handle": str(ig_user_id)}

    def _ig_user_id(self, post) -> str:
        """Resolve the IG professional-account id from post.meta then settings.

        Looks in (in order): ``post.meta['ig_user_id']`` and the global
        ``settings.get('ig_user_id')`` (env ``YTA_IG_USER_ID`` also works).
        """
        if post is not None:
            meta = dict(getattr(post, "meta", None) or {})
            v = meta.get("ig_user_id") or meta.get("instagram_user_id")
            if v:
                return str(v)
        return str(settings.get("ig_user_id", "") or "")

    # -- publish ----------------------------------------------------------
    def publish(self, post, media_path: str) -> dict[str, Any]:
        """Create → poll → publish a Reel; degrade to manual on any issue.

        Requires ``post.meta['public_url']`` (a hosted URL to the mp4). Without
        it we bundle for manual upload with an explanatory reason.
        """
        token = _token()
        if not token:
            return manual_export(self.platform, post, media_path)

        try:
            import httpx  # noqa: F401
        except Exception:  # noqa: BLE001
            res = manual_export(self.platform, post, media_path)
            res["detail"] = "httpx unavailable — bundled for manual upload"
            return res

        meta = dict(getattr(post, "meta", None) or {})
        ig_user_id = self._ig_user_id(post)
        public_url = (meta.get("public_url") or "").strip()

        if not ig_user_id:
            res = manual_export(self.platform, post, media_path)
            res["detail"] = "no ig_user_id — bundled for manual upload"
            return res
        if not public_url:
            # IG cannot accept raw bytes — needs a hosted URL. Bundle instead.
            res = manual_export(self.platform, post, media_path)
            res["detail"] = ("Instagram requires a public video_url "
                             "(set post.meta['public_url']) — bundled for manual upload")
            return res

        try:
            return self._publish_reel(post, ig_user_id, public_url, token, meta)
        except Exception as e:  # noqa: BLE001 — never raise
            log.warning("instagram publish failed for post %s: %s",
                        getattr(post, "id", "?"), e)
            res = manual_export(self.platform, post, media_path)
            res["detail"] = f"Instagram API error ({e}); bundled for manual upload"
            return res

    def _publish_reel(self, post, ig_user_id: str, public_url: str,
                      token: str, meta: dict) -> dict[str, Any]:
        import httpx

        caption = build_caption(post)[:2200]
        share_to_feed = bool(meta.get("share_to_feed", True))

        with httpx.Client(timeout=120.0) as client:
            # 1) create the REELS container.
            create = client.post(
                f"{_GRAPH}/{ig_user_id}/media",
                data={
                    "media_type": "REELS",
                    "video_url": public_url,
                    "caption": caption,
                    "share_to_feed": "true" if share_to_feed else "false",
                    "access_token": token,
                },
            )
            create.raise_for_status()
            container_id = (create.json() or {}).get("id", "")
            if not container_id:
                raise RuntimeError(f"no container id: {create.text[:300]}")

            # 2) poll container status → FINISHED (bounded).
            code = self._poll_container(client, container_id, token)
            if code != "FINISHED":
                if code == "ERROR":
                    raise RuntimeError("container processing ERROR")
                # still IN_PROGRESS after our window — surface as failed so the
                # caller can retry later (container is valid 24h).
                return {"external_id": container_id, "permalink": "",
                        "status": "failed", "mode": "api",
                        "detail": f"container not ready (status_code={code})"}

            # 3) publish the finished container.
            pub = client.post(
                f"{_GRAPH}/{ig_user_id}/media_publish",
                data={"creation_id": container_id, "access_token": token},
            )
            pub.raise_for_status()
            media_id = (pub.json() or {}).get("id", "")

        permalink = self._permalink(media_id, token)
        return {"external_id": media_id or container_id, "permalink": permalink,
                "status": "published", "mode": "api", "detail": "published reel"}

    def _poll_container(self, client, container_id: str, token: str,
                        *, attempts: int = 20) -> Optional[str]:
        """Poll ``GET /{container}?fields=status_code`` until terminal.

        Returns the last ``status_code`` (``FINISHED`` | ``ERROR`` |
        ``IN_PROGRESS`` | ``EXPIRED``). Bounded so it never hangs; transient
        errors are swallowed and retried.
        """
        import time
        code: Optional[str] = None
        for _ in range(attempts):
            try:
                r = client.get(
                    f"{_GRAPH}/{container_id}",
                    params={"fields": "status_code", "access_token": token},
                )
                r.raise_for_status()
                code = (r.json() or {}).get("status_code")
                if code in ("FINISHED", "ERROR", "EXPIRED"):
                    return code
            except Exception as e:  # noqa: BLE001
                log.debug("instagram container poll error (%s)", e)
            time.sleep(3.0)
        return code

    def _permalink(self, media_id: str, token: str) -> str:
        """Best-effort resolve the public permalink of the published media."""
        if not media_id:
            return ""
        try:
            import httpx
            with httpx.Client(timeout=30.0) as client:
                r = client.get(f"{_GRAPH}/{media_id}",
                               params={"fields": "permalink", "access_token": token})
                r.raise_for_status()
                return (r.json() or {}).get("permalink", "") or ""
        except Exception:  # noqa: BLE001
            return ""

    def fetch_metrics(self, post) -> dict[str, Any]:
        """Pull Reel insights via ``GET /{media-id}/insights``.

        Requests the Reels metric set (views/plays, likes, comments, shares,
        saved, reach). Returns ``{}`` on any failure or when unconnected.
        """
        token = _token()
        media_id = (getattr(post, "external_id", "") or "").strip()
        if not token or not media_id:
            return {}
        try:
            import httpx
        except Exception:  # noqa: BLE001
            return {}
        # Reels-supported insight metrics (mid-2026 Graph naming).
        metrics = "plays,reach,likes,comments,shares,saved,total_interactions"
        try:
            with httpx.Client(timeout=30.0) as client:
                r = client.get(
                    f"{_GRAPH}/{media_id}/insights",
                    params={"metric": metrics, "access_token": token},
                )
                r.raise_for_status()
                rows = (r.json() or {}).get("data") or []
        except Exception as e:  # noqa: BLE001
            log.warning("instagram metrics failed for %s: %s", media_id, e)
            return {}

        vals: dict[str, int] = {}
        for row in rows:
            name = row.get("name")
            try:
                v = (row.get("values") or [{}])[0].get("value", 0)
            except Exception:  # noqa: BLE001
                v = 0
            vals[name] = int(v or 0)

        views = vals.get("plays", 0) or vals.get("views", 0)
        return {
            "views": views,
            "likes": vals.get("likes", 0),
            "comments": vals.get("comments", 0),
            "shares": vals.get("shares", 0),
            "saves": vals.get("saved", 0),
            "reach": vals.get("reach", 0),
            "impressions": vals.get("reach", 0),  # IG deprecated impressions for reels
            "raw": {"insights": rows},
        }
