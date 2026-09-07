"""YouTube publishing + analytics service (Google APIs).

This module wraps the Google OAuth "installed app" flow and the YouTube Data /
YouTube Analytics REST APIs. It is intentionally tolerant:

  * It *never* requires network credentials at import time — the heavy google
    libraries are imported lazily inside functions so the rest of the app boots
    even when google-api-python-client isn't installed.
  * ``auth_status()`` never raises; it returns a structured dict the UI/pipeline
    can branch on.
  * The credential-requiring builders (``get_credentials`` / ``get_youtube`` /
    ``get_analytics``) raise a single, clear ``YouTubeAuthError`` when the user
    hasn't connected a channel yet.

Auth artefacts:
  * client secret  -> CONFIG_DIR/client_secret.json   (downloaded from Google Cloud)
  * cached token    -> CONFIG_DIR/token.json           (auto-created + auto-refreshed)

Scopes requested:
  * youtube.upload          — upload videos + set thumbnails
  * youtube                 — manage playlists / read own channel
  * yt-analytics.readonly   — pull per-video & per-channel analytics

All functions here are BLOCKING (they perform synchronous HTTP). Async callers
must wrap them with ``asyncio.to_thread(...)``.
"""
from __future__ import annotations

import datetime as _dt
import logging
from pathlib import Path
from typing import Any, Optional

from ..config import CONFIG_DIR

log = logging.getLogger("youtube")

# ── constants ──────────────────────────────────────────────────────────────
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]

CLIENT_SECRET_FILE = CONFIG_DIR / "client_secret.json"
TOKEN_FILE = CONFIG_DIR / "token.json"

# YouTube Data API "categoryId" — 24 == "Entertainment", a safe default.
DEFAULT_CATEGORY_ID = "24"


class YouTubeAuthError(RuntimeError):
    """Raised by the credential-requiring helpers when YouTube isn't connected."""


# ── lazy google imports ────────────────────────────────────────────────────
def _imports():
    """Import the google client stack lazily.

    Returns a tuple of the symbols we need. Raises ``YouTubeAuthError`` with a
    friendly message if the dependencies aren't installed (so callers degrade
    gracefully instead of crashing on ImportError).
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload
    except Exception as e:  # noqa: BLE001
        raise YouTubeAuthError(
            "Google API libraries are not available — install "
            "google-api-python-client, google-auth-oauthlib and "
            f"google-auth-httplib2 ({e})."
        ) from e
    return (Request, Credentials, InstalledAppFlow, build, HttpError,
            MediaFileUpload)


# ── credentials ────────────────────────────────────────────────────────────
def _load_credentials():
    """Return live, refreshed ``Credentials`` or ``None`` (never raises for the
    'simply not connected' case — only for genuinely corrupt token files)."""
    Request, Credentials, _flow, _build, _http_err, _media = _imports()

    if not TOKEN_FILE.exists():
        return None

    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    except Exception as e:  # noqa: BLE001 — corrupt/old token: treat as not connected
        log.warning("token.json could not be parsed (%s); ignoring", e)
        return None

    # Auto-refresh an expired token using the stored refresh token.
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(creds)
        except Exception as e:  # noqa: BLE001
            log.warning("token refresh failed (%s)", e)
            return creds if creds.valid else None

    return creds if (creds and creds.valid) else None


def _save_token(creds) -> None:
    """Persist the (possibly refreshed) credentials to token.json."""
    try:
        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("could not write token.json: %s", e)


def get_credentials():
    """Return valid credentials or raise ``YouTubeAuthError`` with guidance."""
    if not CLIENT_SECRET_FILE.exists():
        raise YouTubeAuthError(
            f"Missing OAuth client secret at {CLIENT_SECRET_FILE}. "
            "Create an OAuth 'Desktop app' client in Google Cloud and save it there, "
            "then run scripts/auth_youtube.py."
        )
    creds = _load_credentials()
    if creds is None:
        raise YouTubeAuthError(
            "YouTube is not connected. Run `python scripts/auth_youtube.py` "
            "to authorise a channel (creates config/token.json)."
        )
    return creds


def run_oauth_flow(*, port: int = 0):
    """Run the interactive installed-app OAuth flow and persist the token.

    Used by scripts/auth_youtube.py. Opens a local browser, exchanges the code,
    saves token.json and returns the resulting credentials.
    """
    _req, _creds, InstalledAppFlow, _build, _http_err, _media = _imports()
    if not CLIENT_SECRET_FILE.exists():
        raise YouTubeAuthError(
            f"Missing OAuth client secret at {CLIENT_SECRET_FILE}."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), SCOPES)
    creds = flow.run_local_server(port=port, prompt="consent")
    _save_token(creds)
    return creds


# ── service builders ───────────────────────────────────────────────────────
def get_youtube():
    """Build an authenticated YouTube Data API v3 service."""
    _req, _creds, _flow, build, _http_err, _media = _imports()
    creds = get_credentials()
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def get_analytics():
    """Build an authenticated YouTube Analytics API v2 service."""
    _req, _creds, _flow, build, _http_err, _media = _imports()
    creds = get_credentials()
    return build("youtubeAnalytics", "v2", credentials=creds, cache_discovery=False)


# ── status ─────────────────────────────────────────────────────────────────
def auth_status() -> dict[str, Any]:
    """Return connection status without ever raising.

    Shape: ``{"authorized": bool, "reason": str, "channel": {id,title}|None}``.
    """
    if not CLIENT_SECRET_FILE.exists():
        return {"authorized": False,
                "reason": f"No client_secret.json in {CONFIG_DIR}.",
                "channel": None}
    try:
        creds = _load_credentials()
    except YouTubeAuthError as e:
        return {"authorized": False, "reason": str(e), "channel": None}
    except Exception as e:  # noqa: BLE001
        return {"authorized": False, "reason": f"credential error: {e}", "channel": None}

    if creds is None:
        return {"authorized": False,
                "reason": "Not connected — run scripts/auth_youtube.py.",
                "channel": None}

    # Confirm the token actually works by reading the owning channel.
    try:
        yt = get_youtube()
        resp = yt.channels().list(part="id,snippet", mine=True).execute()
        items = resp.get("items") or []
        if not items:
            return {"authorized": True,
                    "reason": "Authorized, but no channel found on this account.",
                    "channel": None}
        ch = items[0]
        return {
            "authorized": True,
            "reason": "Connected.",
            "channel": {"id": ch.get("id"),
                        "title": (ch.get("snippet") or {}).get("title", "")},
        }
    except Exception as e:  # noqa: BLE001
        return {"authorized": False, "reason": f"verification failed: {e}", "channel": None}


# ── upload ─────────────────────────────────────────────────────────────────
def upload_video(
    file_path: str,
    *,
    title: str,
    description: str = "",
    tags: Optional[list[str]] = None,
    privacy: str = "private",
    thumbnail_path: Optional[str] = None,
    publish_at: Optional[_dt.datetime] = None,
    playlist_id: Optional[str] = None,
    category_id: str = DEFAULT_CATEGORY_ID,
) -> dict[str, Any]:
    """Upload a video file (resumable) and return ``{"video_id", "url"}``.

    * ``privacy`` is one of private | unlisted | public.
    * If ``publish_at`` is given the video is uploaded *private* with a
      ``status.publishAt`` timestamp so YouTube auto-publishes it (scheduling).
    * Optionally sets a custom thumbnail and appends the video to a playlist.
    """
    _req, _creds, _flow, _build, HttpError, MediaFileUpload = _imports()

    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"video file not found: {file_path}")

    yt = get_youtube()

    # YouTube tags have a combined <=500 char budget; trim defensively.
    tags = tags or []
    safe_tags: list[str] = []
    budget = 480
    for t in tags:
        t = (t or "").strip()
        if not t:
            continue
        if len(t) + 1 > budget:
            break
        safe_tags.append(t)
        budget -= len(t) + 1

    status: dict[str, Any] = {"selfDeclaredMadeForKids": False}
    if publish_at is not None:
        # Scheduling requires the video to start as private with a publishAt.
        status["privacyStatus"] = "private"
        status["publishAt"] = _to_rfc3339(publish_at)
    else:
        status["privacyStatus"] = _norm_privacy(privacy)

    body = {
        "snippet": {
            "title": (title or "Untitled")[:100],
            "description": description or "",
            "tags": safe_tags,
            "categoryId": str(category_id or DEFAULT_CATEGORY_ID),
        },
        "status": status,
    }

    media = MediaFileUpload(str(p), chunksize=-1, resumable=True,
                            mimetype="video/*")
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status_chunk, response = request.next_chunk()
        # (status_chunk.progress() is available for progress reporting if needed)

    video_id = response["id"]
    url = f"https://www.youtube.com/watch?v={video_id}"

    # Best-effort thumbnail upload (never fail the whole upload over a thumbnail).
    if thumbnail_path and Path(thumbnail_path).exists():
        try:
            yt.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
            ).execute()
        except Exception as e:  # noqa: BLE001
            log.warning("thumbnail upload failed for %s: %s", video_id, e)

    # Best-effort playlist insertion.
    if playlist_id:
        try:
            yt.playlistItems().insert(
                part="snippet",
                body={"snippet": {"playlistId": playlist_id,
                                  "resourceId": {"kind": "youtube#video",
                                                 "videoId": video_id}}},
            ).execute()
        except Exception as e:  # noqa: BLE001
            log.warning("playlist insert failed for %s: %s", video_id, e)

    return {"video_id": video_id, "url": url}


# ── captions ───────────────────────────────────────────────────────────────
def upload_caption(
    video_id: str,
    srt_path: str,
    *,
    language: str = "en",
    name: str = "English",
    is_draft: bool = False,
) -> dict[str, Any]:
    """Upload an ``.srt`` caption track to an existing YouTube ``video_id``.

    Uses the Data API ``captions.insert`` endpoint. ``language`` is a BCP-47
    code (e.g. ``en``); ``name`` is the human-readable track label shown in the
    caption picker. Returns the created caption resource (``{"id", ...}``).

    Raises ``YouTubeAuthError`` if YouTube isn't connected and ``FileNotFoundError``
    if the SRT is missing — callers that must never fail should wrap this.
    """
    _req, _creds, _flow, _build, HttpError, MediaFileUpload = _imports()

    p = Path(srt_path)
    if not p.exists():
        raise FileNotFoundError(f"caption file not found: {srt_path}")

    yt = get_youtube()
    body = {
        "snippet": {
            "videoId": video_id,
            "language": (language or "en"),
            "name": (name or "")[:150],
            "isDraft": bool(is_draft),
        }
    }
    # SubRip is uploaded as text/plain; YouTube auto-detects the SRT format.
    media = MediaFileUpload(str(p), mimetype="text/plain", resumable=False)
    resp = yt.captions().insert(part="snippet", body=body, media_body=media).execute()
    return resp


# ── playlists ──────────────────────────────────────────────────────────────
def ensure_playlist(title: str, *, description: str = "",
                    privacy: str = "public") -> Optional[str]:
    """Find a playlist named ``title`` on the authorised channel, or create it.

    Returns the playlist id, or ``None`` if no title was given. Matching is
    case-insensitive on the exact title. Newly created playlists default to
    ``public`` so videos added to them count toward session watch time.
    """
    title = (title or "").strip()
    if not title:
        return None

    yt = get_youtube()

    # 1) Look for an existing playlist with this exact (case-insensitive) title.
    page_token: Optional[str] = None
    want = title.lower()
    while True:
        resp = yt.playlists().list(
            part="id,snippet", mine=True, maxResults=50, pageToken=page_token,
        ).execute()
        for item in resp.get("items", []) or []:
            existing = ((item.get("snippet") or {}).get("title") or "").strip().lower()
            if existing == want:
                return item.get("id")
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    # 2) None found — create it.
    body = {
        "snippet": {"title": title[:150], "description": (description or "")[:5000]},
        "status": {"privacyStatus": _norm_privacy(privacy)},
    }
    created = yt.playlists().insert(part="snippet,status", body=body).execute()
    return created.get("id")


def add_to_playlist(playlist_id: str, video_id: str) -> dict[str, Any]:
    """Append ``video_id`` to ``playlist_id`` and return the playlistItem resource.

    Raises on API errors; callers that must never fail should wrap this.
    """
    if not playlist_id or not video_id:
        raise ValueError("add_to_playlist requires both playlist_id and video_id")
    yt = get_youtube()
    resp = yt.playlistItems().insert(
        part="snippet",
        body={"snippet": {"playlistId": playlist_id,
                          "resourceId": {"kind": "youtube#video",
                                         "videoId": video_id}}},
    ).execute()
    return resp


# ── analytics ──────────────────────────────────────────────────────────────
def fetch_video_stats(video_id: str) -> dict[str, Any]:
    """Return combined Data-API statistics + Analytics-API metrics for a video.

    Always returns a dict (tolerant of missing analytics rows — newer/zero-view
    videos often have none). Keys include: views, likes, comments, shares,
    estimated_minutes_watched, watch_time_minutes, avg_view_duration_sec,
    avg_view_percentage, subscribers_gained, plus ``raw`` blobs.
    """
    out: dict[str, Any] = {
        "video_id": video_id,
        "views": 0, "likes": 0, "comments": 0, "shares": 0,
        "estimated_minutes_watched": 0.0, "watch_time_minutes": 0.0,
        "avg_view_duration_sec": 0.0, "avg_view_percentage": 0.0,
        "subscribers_gained": 0, "impressions": 0, "ctr": 0.0,
        "raw": {},
    }

    # 1) Data API public statistics (views/likes/comments).
    try:
        yt = get_youtube()
        resp = yt.videos().list(part="statistics,snippet", id=video_id).execute()
        items = resp.get("items") or []
        if items:
            stats = items[0].get("statistics", {}) or {}
            out["views"] = _int(stats.get("viewCount"))
            out["likes"] = _int(stats.get("likeCount"))
            out["comments"] = _int(stats.get("commentCount"))
            out["raw"]["data_api"] = stats
    except YouTubeAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("data-api stats failed for %s: %s", video_id, e)

    # 2) Analytics API richer metrics (watch time, retention, subs, shares).
    try:
        analytics = get_analytics()
        start, end = _analytics_window()
        result = analytics.reports().query(
            ids="channel==MINE",
            startDate=start,
            endDate=end,
            metrics=("estimatedMinutesWatched,averageViewDuration,"
                     "averageViewPercentage,subscribersGained,shares,"
                     "comments,likes"),
            filters=f"video=={video_id}",
        ).execute()
        rows = result.get("rows") or []
        headers = [h.get("name") for h in result.get("columnHeaders", [])]
        if rows:
            row = dict(zip(headers, rows[0]))
            emw = _float(row.get("estimatedMinutesWatched"))
            out["estimated_minutes_watched"] = emw
            out["watch_time_minutes"] = emw
            out["avg_view_duration_sec"] = _float(row.get("averageViewDuration"))
            out["avg_view_percentage"] = _float(row.get("averageViewPercentage"))
            out["subscribers_gained"] = _int(row.get("subscribersGained"))
            out["shares"] = _int(row.get("shares"))
            # Prefer analytics counts when present (they line up with the window).
            if row.get("comments") is not None:
                out["comments"] = _int(row.get("comments")) or out["comments"]
            if row.get("likes") is not None:
                out["likes"] = _int(row.get("likes")) or out["likes"]
            out["raw"]["analytics_api"] = row
    except YouTubeAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("analytics stats failed for %s: %s", video_id, e)

    return out


def fetch_channel_stats(channel_external_id: Optional[str] = None) -> dict[str, Any]:
    """Return channel-level rollups: subscribers, total views, total watch time.

    ``channel_external_id`` is accepted for forward-compatibility; the Analytics
    API can only report on the authenticated owner (``channel==MINE``), so the
    figures always describe the connected channel.
    """
    out: dict[str, Any] = {
        "channel_id": channel_external_id,
        "subscribers": 0, "total_views": 0, "total_watch_time_minutes": 0.0,
        "raw": {},
    }

    # 1) Lifetime totals from the Data API channel statistics.
    try:
        yt = get_youtube()
        if channel_external_id:
            resp = yt.channels().list(part="statistics,snippet",
                                      id=channel_external_id).execute()
        else:
            resp = yt.channels().list(part="statistics,snippet", mine=True).execute()
        items = resp.get("items") or []
        if items:
            stats = items[0].get("statistics", {}) or {}
            out["channel_id"] = items[0].get("id", channel_external_id)
            out["subscribers"] = _int(stats.get("subscriberCount"))
            out["total_views"] = _int(stats.get("viewCount"))
            out["raw"]["data_api"] = stats
    except YouTubeAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("channel data-api stats failed: %s", e)

    # 2) Watch-time over a long window from the Analytics API.
    try:
        analytics = get_analytics()
        start, end = _analytics_window(days=365)
        result = analytics.reports().query(
            ids="channel==MINE",
            startDate=start,
            endDate=end,
            metrics="estimatedMinutesWatched,views,subscribersGained",
        ).execute()
        rows = result.get("rows") or []
        headers = [h.get("name") for h in result.get("columnHeaders", [])]
        if rows:
            row = dict(zip(headers, rows[0]))
            out["total_watch_time_minutes"] = _float(row.get("estimatedMinutesWatched"))
            out["raw"]["analytics_api"] = row
    except YouTubeAuthError:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("channel analytics stats failed: %s", e)

    return out


# ── small helpers ──────────────────────────────────────────────────────────
def _norm_privacy(privacy: str) -> str:
    p = (privacy or "private").lower().strip()
    return p if p in ("private", "unlisted", "public") else "private"


def _to_rfc3339(dt: _dt.datetime) -> str:
    """Serialise a datetime to an RFC-3339 / ISO-8601 'Z' UTC string."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    dt = dt.astimezone(_dt.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _analytics_window(days: int = 90) -> tuple[str, str]:
    """Return (startDate, endDate) YYYY-MM-DD strings for an analytics query."""
    today = _dt.date.today()
    start = today - _dt.timedelta(days=days)
    # End a day ahead to ensure 'today' is inclusive across API timezones.
    end = today + _dt.timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _float(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0
