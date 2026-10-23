"""Clip Hunter — scheduled theme research that finds (and keeps) viral clips.

One run for a :class:`~app.models.Hunt` ("streamers", "celebrities", …):

1. **Research the theme.** Today's headlines for the theme (Google News RSS)
   and what the country is searching (Google Trends RSS) go to the LLM, which
   turns the theme into concrete search phrases and accounts to check — the
   names that matter TODAY, not last year's.
2. **Gather candidates** (no keys needed; each source is best-effort):
   * YouTube Shorts search, sorted by popularity, "today"/"this week";
   * Twitch clips of the theme's streamers (and Twitch's category top clips
     when a free Twitch app key is set);
   * Kick clips (site-wide, per category, per channel);
   * TikTok account feeds (TikTok has no keyless search, so themes watch
     accounts — fan-clip pages, outlets, creators).
3. **Rank** each candidate inside its own platform (views mean different
   things on TikTok and Twitch): velocity (views per hour), engagement,
   reach, duration fit, freshness — minus penalties (compilations, AI fakes,
   gambling, mature). Duplicates across platforms collapse to one.
4. **Keep** the top finds as FoundClip rows, download the best few with their
   creator credit, and optionally hand them on: remix → post → long-form.

Reddit is deliberately absent: its keyless JSON returns 403 and its RSS ends
in November 2026.
"""
from __future__ import annotations

import base64
import difflib
import json
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from urllib.parse import quote, quote_plus

import httpx
from sqlmodel import select

from ..config import settings
from ..db import session_scope
from ..models import FoundClip, Hunt, JobType
from . import news

log = logging.getLogger("hunter")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0 Safari/537.36")

ALL_SOURCES = ["youtube", "twitch", "kick", "tiktok", "news"]

# Starting points per well-known theme; the LLM refreshes them from the news.
THEME_SEEDS: dict[str, dict] = {
    "streamers": {"queries": ["streamer funny moment", "kai cenat stream", "ishowspeed stream", "xqc clip"],
                  "twitch": ["kaicenat", "xqc", "jynxzi", "caseoh_", "zackrawrr", "hasanabi"],
                  "kick": ["adinross", "xqc", "amouranth"], "kick_categories": ["just-chatting"],
                  "tiktok": [], "twitch_game_ids": ["509658"],
                  # "streamers" alone finds hi-fi gear and fantasy-football picks
                  "news_query": '(Twitch OR Kick) streamer OR livestreamer'},
    "celebrities": {"queries": ["celebrity interview moment", "red carpet moment", "talk show funny moment"],
                    "twitch": [], "kick": [], "kick_categories": [], "tiktok": [], "twitch_game_ids": [],
                    "news_topic": "ENTERTAINMENT"},
    "gaming": {"queries": ["gaming clip insane", "esports moment", "speedrun clip"],
               "twitch": [], "kick": [], "kick_categories": [], "tiktok": [], "twitch_game_ids": [],
               "news_query": "video game OR esports"},
    "football": {"queries": ["football skills", "premier league reaction", "soccer funny moment"],
                 "twitch": [], "kick": [], "kick_categories": [], "tiktok": [], "twitch_game_ids": [],
                 "news_query": "football OR soccer match"},
}

_PENALTY_WORDS = ("compilation", "ai generated", "#ai", "ai voice", "sora", "deepfake", "slots",
                  "casino", "gambling", "nsfw", "18+")

# Tragedy, violence and crime are never clip material: no searches for them, no
# clips of them. (Reposting a death or a suicide attempt for views harms real
# people and breaks every platform's rules.) News headlines and search phrases
# get the strict list; clip TITLES the narrower one, because games are full of
# harmless "kills", "deaths" and "RIP my run".
_UNSAFE_STRICT = re.compile(
    r"\b(death|dies|died|dying|killed|murder\w*|suicid\w*|self[- ]harm|overdos\w*|shooting|shot dead|"
    r"stabb\w*|abus\w*|assault\w*|rape\w*|arrest\w*|jail\w*|prison|sentenced|charged|funeral|"
    r"passed away|hospitali[sz]ed|hemorrhage|cancer|terror\w*|war crime|on fire|injur\w*|victim\w*|"
    r"animal cruelty|missing person)\b", re.I)
_UNSAFE_CLIP = re.compile(
    r"\b(suicid\w*|self[- ]harm|overdos\w*|murder\w*|rape\w*|abus\w*|funeral|passed away|"
    r"rest in peace|shot dead|stabb\w*|animal cruelty)\b", re.I)


def unsafe(text: str, *, strict: bool = True) -> bool:
    return bool((_UNSAFE_STRICT if strict else _UNSAFE_CLIP).search(text or ""))


# ══════════════════════════════════════════════════════════════════════════
# research: theme → queries + accounts
# ══════════════════════════════════════════════════════════════════════════
def theme_news(theme: str, *, hours: int = 36, limit: int = 12) -> list[dict]:
    """Today's headlines for the theme (Google News RSS, US English). Known
    themes use a sharper query or Google's own topic feed."""
    seed = THEME_SEEDS.get(theme.strip().lower(), {})
    tail = "&hl=en-US&gl=US&ceid=US:en"
    if seed.get("news_topic"):
        url = f"https://news.google.com/rss/headlines/section/topic/{seed['news_topic']}?{tail[1:]}"
    else:
        q = quote(f"{seed.get('news_query') or theme} when:{max(1, hours // 24)}d")
        url = f"https://news.google.com/rss/search?q={q}{tail}"
    items = news._fetch_rss(url, "Google News")
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = []
    for it in items:
        dt = news._parse_date(it.get("published"))
        if dt and dt < cutoff:
            continue
        if unsafe(it["title"]):
            continue                    # tragedies are not research input for clips
        out.append({"title": it["title"], "source": it.get("source", ""), "url": it.get("url", ""),
                    "published": it.get("published", "")})
    return out[:limit]


def trending_searches(geo: str = "US", limit: int = 15) -> list[str]:
    """What the country is searching right now (Google Trends RSS)."""
    items = news._fetch_rss(f"https://trends.google.com/trending/rss?geo={geo}", "Google Trends")
    return [it["title"] for it in items][:limit]


def _split_keywords(keywords: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Plain phrases vs prefixed accounts ('twitch:name', 'tiktok:@user', 'kick:slug', 'yt:@h')."""
    phrases: list[str] = []
    accounts: dict[str, list[str]] = {"twitch": [], "kick": [], "tiktok": [], "youtube": []}
    for k in keywords or []:
        k = str(k).strip()
        m = re.match(r"^(twitch|kick|tiktok|tt|yt|youtube)\s*:\s*(.+)$", k, re.I)
        if m:
            plat = {"tt": "tiktok", "yt": "youtube"}.get(m.group(1).lower(), m.group(1).lower())
            accounts[plat].append(m.group(2).strip().lstrip("@"))
        elif k:
            phrases.append(k)
    return phrases, accounts


def expand_theme(theme: str, keywords: list[str], headlines: list[dict], trends: list[str]) -> dict:
    """The LLM turns a theme + today's news into searches and accounts to check."""
    seed = THEME_SEEDS.get(theme.strip().lower(), {})
    phrases, accounts = _split_keywords(keywords)
    plan = {"queries": list(dict.fromkeys(phrases + seed.get("queries", []))),
            "twitch": list(dict.fromkeys(accounts["twitch"] + seed.get("twitch", []))),
            "kick": list(dict.fromkeys(accounts["kick"] + seed.get("kick", []))),
            "kick_categories": list(seed.get("kick_categories", [])),
            "tiktok": list(dict.fromkeys(accounts["tiktok"] + seed.get("tiktok", []))),
            "youtube_channels": accounts["youtube"],
            "twitch_game_ids": list(seed.get("twitch_game_ids", [])),
            "names": []}
    try:
        from ..providers import llm
        prompt = (
            f"THEME: {theme}\nUser keywords: {phrases}\n"
            f"Today's headlines for the theme:\n" + "\n".join(f"- {h['title']}" for h in headlines[:12]) +
            "\nTrending searches right now (US): " + ", ".join(trends[:15]) +
            "\n\nYou scout viral short clips for this theme. Ignore headlines and trends that do not "
            "belong to the theme (a word can mean something else, e.g. audio 'streamers' or "
            "fantasy-football 'streamers'). Never list brands or products as accounts. NEVER build a "
            "search around deaths, suicide, self-harm, abuse, crime, arrests, accidents with injuries "
            "or any tragedy — only entertaining moments (funny, impressive, wholesome, reactions, "
            "drama-free highlights). Return JSON:\n"
            '{"names": [people/shows/games in the news today that fit the theme],'
            ' "queries": [6-10 YouTube search phrases that would surface TODAY\'s most viral short clips '
            '(name + moment words, e.g. "kai cenat reacts", not generic)],'
            ' "twitch": [up to 8 Twitch logins relevant now (lowercase, no @)],'
            ' "kick": [up to 6 Kick channel slugs relevant now],'
            ' "tiktok": [up to 6 TikTok accounts that post clips of this theme (no @)]}\n'
            "Only include accounts you are confident exist. Empty lists are fine.")
        raw = llm.complete("You are a trend researcher for a short-form clip channel. JSON only.",
                           prompt, max_tokens=700, temperature=0.4, want_json=True)
        data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0)) if raw else {}
        for key in ("queries", "twitch", "kick", "tiktok", "names"):
            vals = [str(v).strip().lstrip("@") for v in (data.get(key) or []) if str(v).strip()]
            vals = [v for v in vals if not unsafe(v)]
            if key in ("twitch", "kick"):
                vals = [v.lower() for v in vals if re.fullmatch(r"[A-Za-z0-9_\-]{2,30}", v)]
            if key == "tiktok":
                vals = [v for v in vals if re.fullmatch(r"[A-Za-z0-9_.]{2,30}", v)]
            plan[key] = list(dict.fromkeys(plan.get(key, []) + vals))
    except Exception as e:  # noqa: BLE001
        log.info("theme expansion fell back to seeds: %s", e)
    if not plan["queries"]:
        plan["queries"] = [theme]
    plan["queries"] = plan["queries"][:10]
    plan["twitch"] = plan["twitch"][:10]
    plan["kick"] = plan["kick"][:8]
    plan["tiktok"] = plan["tiktok"][:8]
    return plan


# ══════════════════════════════════════════════════════════════════════════
# sources (each returns candidate dicts; never raises)
# ══════════════════════════════════════════════════════════════════════════
def _cand(**kw) -> dict:
    base = {"platform": "", "url": "", "external_id": "", "title": "", "description": "",
            "creator": "", "creator_url": "", "views": 0, "likes": 0, "comments": 0, "shares": 0,
            "duration": 0.0, "published_at": None, "thumbnail_url": "", "via": "", "query": ""}
    base.update({k: v for k, v in kw.items() if v is not None})
    return base


def _yt_sp(window: str = "today", *, shorts: bool = True, cc: bool = False) -> str:
    """YouTube search filter (protobuf in base64): upload date + Shorts (+ CC).

    Relevance order on purpose: since early 2026 the "popularity" sort combined
    with these filters returns an empty page for most phrases. Views are ranked
    here afterwards anyway. Creative-Commons Shorts barely exist, so the CC
    variant asks for any video under 4 minutes instead."""
    date = {"hour": 1, "today": 2, "week": 3, "month": 4}.get(window, 2)
    filt = bytes([0x08, date])
    if cc:
        filt += bytes([0x18, 0x01, 0x30, 0x01])       # under 4 minutes + Creative Commons
    elif shorts:
        filt += bytes([0x10, 0x09])                   # Shorts
    return base64.b64encode(bytes([0x12, len(filt)]) + filt).decode()


def _views(text: str) -> int:
    """'1.2M views' / '843K' / '12,345 views' → int."""
    t = (text or "").replace(",", "").strip().lower()
    m = re.search(r"([\d.]+)\s*([kmb]?)", t)
    if not m:
        return 0
    n = float(m.group(1))
    return int(n * {"k": 1e3, "m": 1e6, "b": 1e9}.get(m.group(2), 1))


def _txt(node) -> str:
    if not isinstance(node, dict):
        return ""
    return node.get("simpleText") or "".join(r.get("text", "") for r in (node.get("runs") or []))


def _clock(text: str) -> float:
    """'1:05' / '12:03:01' → seconds."""
    parts = [p for p in re.findall(r"\d+", text or "")]
    if not parts:
        return 0.0
    secs = 0
    for p in parts[-3:]:
        secs = secs * 60 + int(p)
    return float(secs)


def _ago(text: str) -> datetime | None:
    """'3 hours ago' / 'Streamed 2 days ago' → an approximate UTC datetime."""
    m = re.search(r"(\d+)\s*(second|minute|hour|day|week|month|year)", (text or "").lower())
    if not m:
        return None
    n = int(m.group(1))
    unit = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800,
            "month": 2592000, "year": 31536000}[m.group(2)]
    return datetime.now(timezone.utc) - timedelta(seconds=n * unit)


def youtube_search(query: str, *, window: str = "today", cc: bool = False, limit: int = 20) -> list[dict]:
    """Recent Shorts for ``query`` (today, widened to this week when today is thin).

    The page itself is read first (it carries "3 hours ago", which gives real
    velocity); yt-dlp's search extractor is the fallback."""
    def page(win: str) -> tuple[str, list[dict]]:
        u = (f"https://www.youtube.com/results?search_query={quote_plus(query)}"
             f"&sp={quote(_yt_sp(win, shorts=True, cc=cc))}&gl=US&hl=en")
        return u, _youtube_search_page(u, query, limit)

    url, out = page(window)
    if len(out) < 5 and window in ("hour", "today"):
        _, more = page("week")
        seen = {c["external_id"] for c in out}
        out += [c for c in more if c["external_id"] not in seen]
    if out:
        return out[:limit]
    try:
        import yt_dlp
        from .sources import ydl_opts
        with yt_dlp.YoutubeDL(ydl_opts(extract_flat=True, skip_download=True, playlistend=limit)) as ydl:
            res = ydl.extract_info(url, download=False) or {}
        for e in (res.get("entries") or [])[:limit]:
            if not e or not e.get("id"):
                continue
            out.append(_cand(platform="youtube", external_id=e["id"],
                             url=f"https://www.youtube.com/shorts/{e['id']}",
                             title=e.get("title") or "", creator=e.get("channel") or e.get("uploader") or "",
                             creator_url=e.get("channel_url") or "", views=int(e.get("view_count") or 0),
                             duration=float(e.get("duration") or 0), via="youtube_search", query=query))
    except Exception as e:  # noqa: BLE001
        log.debug("yt-dlp youtube search failed (%s): %s", query, e)
    return out


def _youtube_search_page(url: str, query: str, limit: int) -> list[dict]:
    """Fallback: read the Shorts grid straight from the page's ytInitialData."""
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": UA, "Accept-Language": "en-US,en"},
                          follow_redirects=True) as c:
            html = c.get(url).text
        m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
        if not m:
            return []
        data = json.loads(m.group(1))
    except Exception as e:  # noqa: BLE001
        log.debug("youtube page parse failed: %s", e)
        return []
    found: list[dict] = []

    def walk(node):
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            if "shortsLockupViewModel" in node:
                v = node["shortsLockupViewModel"]
                vid = (((v.get("onTap") or {}).get("innertubeCommand") or {}).get("reelWatchEndpoint") or {}).get("videoId")
                ov = v.get("overlayMetadata") or {}
                title = ((ov.get("primaryText") or {}).get("content")) or ""
                views = _views(((ov.get("secondaryText") or {}).get("content")) or "")
                if vid:
                    found.append(_cand(platform="youtube", external_id=vid,
                                       url=f"https://www.youtube.com/shorts/{vid}", title=title,
                                       views=views, via="youtube_page", query=query))
                return
            if "reelItemRenderer" in node:
                v = node["reelItemRenderer"]
                vid = v.get("videoId")
                title = ((v.get("headline") or {}).get("simpleText")) or ""
                views = _views(((v.get("viewCountText") or {}).get("simpleText")) or "")
                if vid:
                    found.append(_cand(platform="youtube", external_id=vid,
                                       url=f"https://www.youtube.com/shorts/{vid}", title=title,
                                       views=views, via="youtube_page", query=query))
                return
            if "videoRenderer" in node:
                # With the Shorts filter on, YouTube serves Shorts as plain video rows.
                v = node["videoRenderer"]
                vid = v.get("videoId")
                title = "".join(r.get("text", "") for r in ((v.get("title") or {}).get("runs") or []))
                views = _views(_txt(v.get("viewCountText")) or _txt(v.get("shortViewCountText")))
                owner = "".join(r.get("text", "") for r in ((v.get("ownerText") or {}).get("runs") or []))
                if vid:
                    found.append(_cand(platform="youtube", external_id=vid,
                                       url=f"https://www.youtube.com/shorts/{vid}", title=title,
                                       creator=owner, views=views,
                                       duration=_clock(_txt(v.get("lengthText"))),
                                       published_at=_ago(_txt(v.get("publishedTimeText"))),
                                       via="youtube_page", query=query))
                return
            for val in node.values():
                walk(val)
        elif isinstance(node, list):
            for val in node:
                walk(val)

    walk(data)
    return found


def twitch_channel_clips(login: str, *, window: str = "24hr", limit: int = 15) -> list[dict]:
    url = f"https://www.twitch.tv/{login}/clips?filter=clips&range={window}"
    out: list[dict] = []
    try:
        import yt_dlp
        from .sources import ydl_opts
        with yt_dlp.YoutubeDL(ydl_opts(extract_flat=True, skip_download=True, playlistend=limit)) as ydl:
            res = ydl.extract_info(url, download=False) or {}
        for e in (res.get("entries") or [])[:limit]:
            if not e:
                continue
            ts = e.get("timestamp")
            out.append(_cand(platform="twitch", external_id=str(e.get("id") or ""),
                             url=e.get("url") or e.get("webpage_url") or "", title=e.get("title") or "",
                             creator=login, creator_url=f"https://www.twitch.tv/{login}",
                             views=int(e.get("view_count") or 0), duration=float(e.get("duration") or 0),
                             published_at=datetime.fromtimestamp(ts, timezone.utc) if ts else None,
                             thumbnail_url=e.get("thumbnail") or "", via="twitch_channel", query=login))
    except Exception as e:  # noqa: BLE001
        log.debug("twitch clips failed (%s): %s", login, e)
    return [c for c in out if c["url"]]


_TWITCH_TOKEN: dict[str, Any] = {}


def _twitch_token() -> tuple[str, str] | None:
    cid, secret = settings.key("twitch"), settings.key("twitch_secret")
    if not cid or not secret:
        return None
    if _TWITCH_TOKEN.get("exp", 0) > time.time() + 60:
        return cid, _TWITCH_TOKEN["token"]
    try:
        r = httpx.post("https://id.twitch.tv/oauth2/token", timeout=15,
                       params={"client_id": cid, "client_secret": secret, "grant_type": "client_credentials"})
        r.raise_for_status()
        data = r.json()
        _TWITCH_TOKEN.update(token=data["access_token"], exp=time.time() + int(data.get("expires_in", 3600)))
        return cid, _TWITCH_TOKEN["token"]
    except Exception as e:  # noqa: BLE001
        log.info("twitch app token failed: %s", e)
        return None


def twitch_category_clips(game_id: str, *, hours: int = 24, limit: int = 40) -> list[dict]:
    """Helix top clips of a category (needs the free Twitch app key in Settings)."""
    auth = _twitch_token()
    if not auth:
        return []
    cid, token = auth
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        r = httpx.get("https://api.twitch.tv/helix/clips", timeout=15,
                      headers={"Client-Id": cid, "Authorization": f"Bearer {token}"},
                      params={"game_id": game_id, "started_at": start, "first": min(100, limit)})
        r.raise_for_status()
        rows = r.json().get("data") or []
    except Exception as e:  # noqa: BLE001
        log.info("helix clips failed: %s", e)
        return []
    out = []
    for d in rows:
        created = news._parse_date(d.get("created_at"))
        out.append(_cand(platform="twitch", external_id=d.get("id", ""), url=d.get("url", ""),
                         title=d.get("title", ""), creator=d.get("broadcaster_name", ""),
                         creator_url=f"https://www.twitch.tv/{(d.get('broadcaster_name') or '').lower()}",
                         views=int(d.get("view_count") or 0), duration=float(d.get("duration") or 0),
                         published_at=created, thumbnail_url=d.get("thumbnail_url", ""),
                         via="twitch_helix", query=f"game {game_id}"))
    return out


def _kick_get(path: str) -> dict | list | None:
    url = f"https://kick.com{path}"
    try:
        r = httpx.get(url, timeout=15, headers={"User-Agent": UA, "Accept": "application/json"})
        if r.status_code == 200:
            return r.json()
    except Exception:  # noqa: BLE001
        pass
    try:
        from curl_cffi import requests as creq
        r = creq.get(url, impersonate="chrome", timeout=20)
        if r.status_code == 200:
            return r.json()
    except Exception as e:  # noqa: BLE001
        log.debug("kick %s failed: %s", path, e)
    return None


def kick_clips(*, channel: str = "", category: str = "", window: str = "day", limit: int = 20) -> list[dict]:
    if channel:
        path = f"/api/v2/channels/{channel}/clips?sort=view&time={window}"
    elif category:
        path = f"/api/v2/categories/{category}/clips?sort=view&time={window}"
    else:
        path = f"/api/v2/clips?sort=view&time={window}"
    data = _kick_get(path)
    rows = (data.get("clips") if isinstance(data, dict) else data) or []
    out = []
    for d in rows[:limit]:
        if not isinstance(d, dict):
            continue
        ch = d.get("channel") or {}
        cat = (d.get("category") or {}).get("name", "")
        if d.get("is_mature") or "casino" in cat.lower() or "slots" in cat.lower():
            continue
        slug = ch.get("slug") or ch.get("username") or channel
        clip_id = d.get("id") or ""
        out.append(_cand(platform="kick", external_id=str(clip_id),
                         url=f"https://kick.com/{slug}/clips/{clip_id}" if slug and clip_id else "",
                         title=d.get("title") or "", creator=ch.get("username") or slug or "",
                         creator_url=f"https://kick.com/{slug}" if slug else "",
                         views=int(d.get("view_count") or d.get("views") or 0),
                         likes=int(d.get("likes") or d.get("likes_count") or 0),
                         duration=float(d.get("duration") or 0),
                         published_at=news._parse_date(d.get("created_at")),
                         thumbnail_url=d.get("thumbnail_url") or "", via="kick",
                         query=channel or category or "site"))
    return [c for c in out if c["url"]]


def tiktok_account(user: str, *, limit: int = 25) -> list[dict]:
    out: list[dict] = []
    try:
        import yt_dlp
        from .sources import ydl_opts
        with yt_dlp.YoutubeDL(ydl_opts(extract_flat=True, skip_download=True, playlistend=limit)) as ydl:
            res = ydl.extract_info(f"https://www.tiktok.com/@{user}", download=False) or {}
        for e in (res.get("entries") or [])[:limit]:
            if not e:
                continue
            ts = e.get("timestamp")
            vid = str(e.get("id") or "")
            if not ts and vid.isdigit():
                ts = int(vid) >> 32                    # TikTok ids carry their creation time
            out.append(_cand(platform="tiktok", external_id=vid,
                             url=e.get("url") or e.get("webpage_url") or f"https://www.tiktok.com/@{user}/video/{vid}",
                             title=(e.get("title") or e.get("description") or "")[:200],
                             description=e.get("description") or "", creator=user,
                             creator_url=f"https://www.tiktok.com/@{user}",
                             views=int(e.get("view_count") or 0), likes=int(e.get("like_count") or 0),
                             comments=int(e.get("comment_count") or 0), shares=int(e.get("repost_count") or 0),
                             duration=float(e.get("duration") or 0),
                             published_at=datetime.fromtimestamp(ts, timezone.utc) if ts else None,
                             via="tiktok_account", query=user))
    except Exception as e:  # noqa: BLE001
        log.debug("tiktok %s failed: %s", user, e)
    return out


# ══════════════════════════════════════════════════════════════════════════
# ranking
# ══════════════════════════════════════════════════════════════════════════
def _percentiles(values: list[float]) -> list[float]:
    if not values:
        return []
    order = sorted(values)
    n = len(order)
    return [(sum(1 for v in order if v < x) + 0.5 * sum(1 for v in order if v == x)) / n for x in values]


def _dur_fit(d: float) -> float:
    if d <= 0:
        return 0.5
    if d < 8:
        return 0.3
    if d <= 60:
        return 1.0
    if d >= 180:
        return 0.0
    return 1.0 - (d - 60) / 120.0


def rank(cands: list[dict], *, max_age_hours: float, assumed_age: float = 12.0) -> list[dict]:
    now = datetime.now(timezone.utc)
    by_plat: dict[str, list[dict]] = {}
    for c in cands:
        pub = c.get("published_at")
        age = max(0.5, (now - pub).total_seconds() / 3600) if isinstance(pub, datetime) else assumed_age
        c["age_h"] = round(age, 1)
        views = max(0, int(c.get("views") or 0))
        c["velocity"] = views / age
        eng = (c.get("likes", 0) + 2 * c.get("comments", 0) + 3 * c.get("shares", 0))
        c["engagement"] = eng / views if views and eng else None
        by_plat.setdefault(c["platform"], []).append(c)
    for plat, group in by_plat.items():
        pv = _percentiles([c["velocity"] for c in group])
        pr = _percentiles([float(c.get("views") or 0) for c in group])
        engs = [c["engagement"] for c in group if c["engagement"] is not None]
        med = sorted(engs)[len(engs) // 2] if engs else 0.0
        pe = _percentiles([c["engagement"] if c["engagement"] is not None else med for c in group])
        for c, v, r, e in zip(group, pv, pr, pe):
            c["_p"] = (v, r, e)
    # reach across ALL platforms (log views): a 400-view Twitch clip may top its
    # own platform, but it should not outrank a 400k-view Short
    glob = _percentiles([math.log10(1 + max(0, int(c.get("views") or 0))) for c in cands])
    for c, g in zip(cands, glob):
        v, r, e = c.pop("_p", (0.5, 0.5, 0.5))
        title = (c.get("title") or "").lower()
        penalty = 0.25 if any(w in title for w in _PENALTY_WORDS) else 0.0
        if c["age_h"] > max_age_hours:
            penalty += 0.6
        if len(re.sub(r"[^a-z]", "", title)) < 3:
            penalty += 0.15                 # "x", "904385", "!!!" — no idea what it is
        raw = (0.28 * v + 0.15 * e + 0.10 * r + 0.17 * g + 0.15 * _dur_fit(float(c.get("duration") or 0))
               + 0.15 * math.exp(-c["age_h"] / 24.0) - penalty)
        c["score"] = round(100 * max(0.0, min(1.0, raw)), 1)
    return sorted(cands, key=lambda c: c["score"], reverse=True)


def ai_relevance(cands: list[dict], theme: str, *, language: str = "en", top: int = 90) -> list[dict]:
    """One LLM pass over the best candidates: does each fit the theme, is it in the
    channel's language, is it an actual moment (not spam / a placeholder title)?
    Scales each score by its relevance. Unrated candidates (beyond ``top``, or
    skipped by the model) get a neutral-low factor so they never jump the rated."""
    head = cands[:top]
    if not head:
        return cands
    listing = [{"i": i, "title": (c.get("title") or "")[:120], "creator": c.get("creator", ""),
                "platform": c["platform"], "views": c.get("views", 0)} for i, c in enumerate(head)]
    try:
        from ..providers import llm
        raw = llm.complete(
            "You curate clips for a short-form channel. JSON only.",
            f"Theme: {theme}. Channel language: {language}.\nRate each clip 0-1 for how well it fits the "
            "theme AND would entertain this channel's audience. Score 0 for: other languages than the "
            "channel's, spam or meaningless titles, sexual bait, gambling, tragedies, anything unrelated.\n"
            f"Clips: {json.dumps(listing, ensure_ascii=False)}\n"
            'JSON: {"ratings": [{"i": 0, "r": 0.8}]}',
            max_tokens=2400, temperature=0.1, want_json=True)
        data = json.loads(re.search(r"\{.*\}", raw or "", re.S).group(0))
        rel = {int(x["i"]): max(0.0, min(1.0, float(x["r"]))) for x in data.get("ratings") or []
               if str(x.get("i", "")).lstrip("-").isdigit()}
    except Exception as e:  # noqa: BLE001
        log.info("relevance pass skipped: %s", e)
        return cands
    for i, c in enumerate(cands):
        r = rel.get(i) if i < len(head) else None
        if r is not None:
            c["relevance"] = r
        c["score"] = round(c["score"] * (0.35 + 0.65 * (r if r is not None else 0.35)), 1)
    return sorted(cands, key=lambda c: c["score"], reverse=True)


def dedupe(cands: list[dict], known_urls: set[str]) -> list[dict]:
    """One row per clip: same id/url, or near-identical titles across platforms
    (the earliest original wins; Twitch/Kick originals beat re-uploads)."""
    out: list[dict] = []
    seen: set[str] = set()
    pref = {"twitch": 0, "kick": 0, "tiktok": 1, "youtube": 2}
    for c in sorted(cands, key=lambda c: (pref.get(c["platform"], 3), -c.get("score", 0))):
        key = f"{c['platform']}:{c.get('external_id') or c['url']}"
        if key in seen or c["url"] in known_urls:
            continue
        t = re.sub(r"[^a-z0-9 ]", "", (c.get("title") or "").lower()).strip()
        dup = next((o for o in out if t and len(t) > 12 and difflib.SequenceMatcher(
            None, t, re.sub(r"[^a-z0-9 ]", "", (o.get("title") or "").lower()).strip()).ratio() >= 0.85), None)
        if dup:
            dup.setdefault("also_seen", []).append(c["url"])
            continue
        seen.add(key)
        out.append(c)
    return sorted(out, key=lambda c: c.get("score", 0), reverse=True)


# ══════════════════════════════════════════════════════════════════════════
# the run
# ══════════════════════════════════════════════════════════════════════════
def _known_urls() -> set[str]:
    with session_scope() as s:
        return {u for u in s.exec(select(FoundClip.url)).all() if u}


def gather(plan: dict, sources_on: list[str], *, cc_only: bool, window: str,
           emit: Callable | None = None) -> list[dict]:
    tasks: list[tuple[str, Callable[[], list[dict]]]] = []
    if "youtube" in sources_on:
        for q in plan["queries"]:
            tasks.append((f"YouTube “{q}”", lambda q=q: youtube_search(q, window=window, cc=cc_only)))
    if "twitch" in sources_on:
        rng = "24hr" if window in ("hour", "today") else "7d"
        for login in plan["twitch"]:
            tasks.append((f"Twitch {login}", lambda l=login: twitch_channel_clips(l, window=rng)))
        for gid in plan.get("twitch_game_ids", []):
            tasks.append((f"Twitch category {gid}", lambda g=gid: twitch_category_clips(g)))
    if "kick" in sources_on:
        kw = "day" if window in ("hour", "today") else "week"
        for slug in plan["kick"]:
            tasks.append((f"Kick {slug}", lambda s=slug: kick_clips(channel=s, window=kw)))
        for cat in plan.get("kick_categories", []):
            tasks.append((f"Kick {cat}", lambda c=cat: kick_clips(category=c, window=kw)))
    if "tiktok" in sources_on:
        for user in plan["tiktok"]:
            tasks.append((f"TikTok @{user}", lambda u=user: tiktok_account(u)))
    found: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [(label, pool.submit(fn)) for label, fn in tasks]
        for label, fut in futs:
            try:
                rows = fut.result(timeout=120)
            except Exception as e:  # noqa: BLE001
                rows = []
                log.debug("%s failed: %s", label, e)
            found.extend(rows)
            if emit:
                emit(level="info", stage="hunt", message=f"{label}: {len(rows)} found")
    return found


def run_hunt(job_id: int, params: dict, emit, cancelled) -> dict:
    """JobType.HUNT handler."""
    params = params or {}
    hunt = _load_hunt(params)
    theme = hunt["theme"] or hunt["name"]
    filt = {**{"max_age_hours": settings.get("hunt_max_age_hours", 72),
               "max_duration": settings.get("hunt_max_duration", 180),
               "min_views": settings.get("hunt_min_views", 0),
               "limit": settings.get("hunt_limit", 30), "cc_only": False, "window": "today"},
            **(hunt.get("filters") or {})}
    acts = {**{"download": settings.get("hunt_download", 6), "remix": False, "post": False,
               "longform": False, "platforms": ["youtube", "tiktok", "instagram", "facebook"]},
            **(hunt.get("actions") or {})}
    srcs = [s for s in (hunt.get("sources") or settings.get("hunt_sources") or ALL_SOURCES) if s in ALL_SOURCES]
    _set_hunt(hunt.get("id"), status="running", last_job_id=job_id)
    try:
        emit(level="info", stage="research", message=f"Researching “{theme}” — today's news and trends…",
             progress=0.03)
        # The news is the research input even when "news" is not a clip source.
        headlines = theme_news(theme)
        trends = trending_searches()
        plan = expand_theme(theme, hunt.get("keywords") or [], headlines, trends)
        emit(level="info", stage="research",
             message=f"Plan: {len(plan['queries'])} searches, {len(plan['twitch'])} Twitch, "
                     f"{len(plan['kick'])} Kick, {len(plan['tiktok'])} TikTok accounts"
                     + (f" · in the news: {', '.join(plan['names'][:5])}" if plan.get("names") else ""),
             data={"plan": plan}, progress=0.1)
        if cancelled():
            return {"cancelled": True}

        cands = gather(plan, srcs, cc_only=bool(filt.get("cc_only")), window=str(filt.get("window") or "today"),
                       emit=emit)
        emit(level="info", stage="rank", message=f"{len(cands)} candidates — ranking…", progress=0.45)
        max_dur = float(filt.get("max_duration") or 180)
        min_views = int(filt.get("min_views") or 0)
        cands = [c for c in cands if c["url"] and (not c["duration"] or c["duration"] <= max_dur)
                 and int(c.get("views") or 0) >= min_views
                 and not unsafe(f"{c.get('title', '')} {c.get('description', '')[:200]}", strict=False)]
        ranked = rank(cands, max_age_hours=float(filt.get("max_age_hours") or 72),
                      assumed_age=12.0 if str(filt.get("window")) in ("hour", "today") else 84.0)
        ranked = dedupe(ranked, _known_urls())
        emit(level="info", stage="rank", message="AI check: theme fit, language, junk…", progress=0.5)
        ranked = ai_relevance(ranked, theme, language=str(filt.get("language") or "en"))
        ranked = [c for c in ranked if c.get("relevance", 1.0) >= 0.2][: int(filt.get("limit") or 30)]
        news_ctx = [h["title"] for h in headlines[:8]]
        ids = _persist(hunt, theme, ranked, news_ctx, plan)
        emit(level="success", stage="rank", message=f"Kept {len(ids)} new clips for “{theme}”", progress=0.55)

        want = int(acts.get("download") or 0)
        downloaded = _download_top(ids[: want * 3], want, max_dur, emit, cancelled,
                                   language=str(filt.get("language") or "en")) if want else []
        result: dict[str, Any] = {"found": len(ids), "downloaded": len(downloaded), "found_ids": ids,
                                  "plan": plan, "headlines": headlines[:8]}

        if acts.get("remix") and downloaded and not cancelled():
            from . import remix
            emit(level="info", stage="remix", message=f"Remixing {len(downloaded)} clip(s)…", progress=0.75)
            made = remix.remix_many(downloaded, emit=emit, cancelled=cancelled,
                                    voiceover=acts.get("voiceover"), platforms=acts.get("platforms"),
                                    post=bool(acts.get("post")))
            result["remixed"] = made
        if acts.get("longform") and downloaded and not cancelled():
            from ..jobs import manager
            jid = manager.submit(JobType.COMPILE, title=f"Long-form: {theme}",
                                 channel_id=hunt.get("channel_id"),
                                 params={"found_ids": downloaded, "theme": theme,
                                         "channel_id": hunt.get("channel_id")})
            result["compile_job"] = jid
            emit(level="info", stage="longform", message=f"Long-form agent started (job #{jid})")
        _set_hunt(hunt.get("id"), status="idle", last_run_at=datetime.utcnow(),
                  stats={"last_found": len(ids), "last_downloaded": len(downloaded),
                         "last_plan": plan, "last_headlines": headlines[:6]})
        try:
            from .notify import notify
            if ids:
                notify("ready", f"🔎 {theme}: {len(ids)} new clips", f"{len(downloaded)} downloaded and ready to remix")
        except Exception:  # noqa: BLE001
            pass
        emit(level="success", stage="hunt", message=f"Hunt done: {len(ids)} found, {len(downloaded)} downloaded",
             progress=1.0)
        return result
    except Exception:
        _set_hunt(hunt.get("id"), status="failed")
        raise


def _load_hunt(params: dict) -> dict:
    if params.get("hunt_id"):
        with session_scope() as s:
            h = s.get(Hunt, int(params["hunt_id"]))
            if not h:
                raise ValueError("hunt not found")
            return h.model_dump()
    theme = (params.get("theme") or "").strip()
    if not theme:
        raise ValueError("a theme is required")
    return {"id": None, "name": theme, "theme": theme, "keywords": params.get("keywords") or [],
            "sources": params.get("sources") or [], "filters": params.get("filters") or {},
            "actions": params.get("actions") or {}, "channel_id": params.get("channel_id")}


def _set_hunt(hunt_id: int | None, **fields) -> None:
    if not hunt_id:
        return
    with session_scope() as s:
        h = s.get(Hunt, hunt_id)
        if not h:
            return
        for k, v in fields.items():
            if k == "stats":
                h.stats = {**(h.stats or {}), **(v or {})}
            else:
                setattr(h, k, v)
        h.updated_at = datetime.utcnow()
        s.add(h)


def _persist(hunt: dict, theme: str, ranked: list[dict], news_ctx: list[str], plan: dict) -> list[int]:
    ids: list[int] = []
    with session_scope() as s:
        for c in ranked:
            pub = c.get("published_at")
            row = FoundClip(hunt_id=hunt.get("id"), theme=theme, platform=c["platform"], url=c["url"],
                            external_id=c.get("external_id") or "", title=(c.get("title") or "")[:300],
                            description=(c.get("description") or "")[:3000], creator=c.get("creator") or "",
                            creator_url=c.get("creator_url") or "", views=int(c.get("views") or 0),
                            likes=int(c.get("likes") or 0), comments=int(c.get("comments") or 0),
                            duration=float(c.get("duration") or 0),
                            published_at=pub.astimezone(timezone.utc).replace(tzinfo=None) if isinstance(pub, datetime) else None,
                            thumbnail_url=c.get("thumbnail_url") or "", score=float(c.get("score") or 0),
                            status="found",
                            meta={"via": c.get("via"), "query": c.get("query"), "age_h": c.get("age_h"),
                                  "velocity": round(c.get("velocity") or 0, 1), "shares": c.get("shares", 0),
                                  "relevance": c.get("relevance"),
                                  "also_seen": c.get("also_seen", []), "news": news_ctx,
                                  "names": plan.get("names", [])[:8]})
            s.add(row)
            s.flush()
            ids.append(row.id)
    return ids


def _speech_check(path: str) -> dict:
    """Spoken language + word count of a downloaded clip (GPU Whisper, cached —
    the remix and the long-form agent reuse the same transcript)."""
    try:
        from . import transcribe
        tr = transcribe.transcribe(path)
        return {"language": tr.get("language") or "", "words": len(tr.get("words") or []),
                "said": " ".join(w["word"] for w in (tr.get("words") or [])[:120])}
    except Exception as e:  # noqa: BLE001
        log.debug("speech check failed: %s", e)
        return {}


def download_found(found_id: int, *, emit=None, max_duration: float | None = None,
                   language: str | None = None) -> dict:
    """Download one FoundClip (with its creator credit) — reused by the API.

    With ``language`` set, a clip whose SPEECH is in another language (titles
    lie: an English title over Spanish talk) is marked rejected, as is one whose
    words turn out to be about a tragedy."""
    from . import sources
    with session_scope() as s:
        f = s.get(FoundClip, found_id)
        if not f:
            raise ValueError("found clip not found")
        url = f.url
        f.status = "downloading"
        s.add(f)
    try:
        got = sources.fetch(url, dest="found", max_duration=max_duration, emit=emit)
    except Exception as e:  # noqa: BLE001
        with session_scope() as s:
            f = s.get(FoundClip, found_id)
            f.status = "failed"
            f.meta = {**(f.meta or {}), "error": str(e)[:300]}
            s.add(f)
        raise
    info = got["info"]
    speech = _speech_check(got["path"])
    reject = ""
    if language and speech.get("words", 0) >= 20 and speech.get("language") \
            and not speech["language"].lower().startswith(language.lower()[:2]):
        reject = f"speech is {speech['language']}, not {language}"
    elif unsafe(speech.get("said", ""), strict=False):
        reject = "sensitive topic in the speech"
    with session_scope() as s:
        f = s.get(FoundClip, found_id)
        f.status = "rejected" if reject else "ready"
        f.local_path = got["path"]
        f.duration = float(info.get("duration") or f.duration or 0)
        f.creator = f.creator or info.get("creator") or ""
        f.creator_url = f.creator_url or info.get("creator_url") or ""
        f.views = max(f.views, int(info.get("view_count") or 0))
        f.likes = max(f.likes, int(info.get("like_count") or 0))
        f.meta = {**(f.meta or {}), "license": info.get("license"), "tags": info.get("tags") or [],
                  "width": info.get("width"), "height": info.get("height"),
                  "language": speech.get("language"), "speech_words": speech.get("words"),
                  "reject_reason": reject or None}
        f.updated_at = datetime.utcnow()
        s.add(f)
    if reject and emit:
        emit(level="warn", stage="download", message=f"rejected #{found_id}: {reject}")
    return {**got, "rejected": reject}


def _download_top(ids: list[int], want: int, max_dur: float, emit, cancelled,
                  language: str | None = None) -> list[int]:
    """Download down the ranked list until ``want`` clips passed the speech check."""
    done: list[int] = []
    for i, fid in enumerate(ids):
        if cancelled() or len(done) >= want:
            break
        try:
            emit(level="info", stage="download", message=f"Downloading #{fid} ({len(done) + 1}/{want})…",
                 progress=0.55 + 0.2 * len(done) / max(1, want))
            got = download_found(fid, max_duration=max_dur, language=language, emit=emit)
            if not got.get("rejected"):
                done.append(fid)
        except Exception as e:  # noqa: BLE001
            emit(level="warn", stage="download", message=f"skip #{fid}: {str(e)[:160]}")
    return done
