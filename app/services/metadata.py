"""Research-backed titles, captions and tags — one package per platform.

A clip only travels if people searching for it can find it, so the words around
it are researched, not guessed:

1. **What is in the clip** — its transcript, the source title/description, the
   creator, and (for hunted clips) the news headlines that made it relevant.
2. **What people type** — YouTube's own search suggestions for the subject
   (free, no key): the phrases real viewers use this week.
3. **What already wins** — the titles and view counts of the top videos on that
   subject right now (yt-dlp search metadata), so the title fits the format
   that is working instead of fighting it.

The LLM then writes a package per platform under that platform's rules (title
length, hashtag counts, caption style). Every external clip keeps a credit line.
Works without the research step too (offline → transcript + source only).
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any
from urllib.parse import quote

import httpx

from ..providers import llm

log = logging.getLogger("metadata")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0 Safari/537.36"
_STOP = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "is", "are", "as", "at",
         "by", "with", "its", "this", "that", "from", "has", "was", "it", "be", "will", "now",
         "how", "why", "what", "you", "your", "i", "me", "my", "we", "he", "she", "they", "his",
         "her", "just", "so", "but", "not", "no", "yes", "do", "did", "got", "get", "all", "out",
         "up", "like", "when", "who", "into", "after", "about", "over", "new", "vs", "shorts"}

# Per-platform rules the writer must follow (2026 practice; kept in one place so
# they are easy to retune).
PLATFORM_RULES = {
    "youtube": "YouTube Shorts: title 40-70 characters, the searched keyword in the first 3 words, "
               "no clickbait the clip does not pay off; description 1-3 short lines + 3-5 hashtags "
               "(#shorts first); 8-15 tags (search phrases, lower-case).",
    "tiktok": "TikTok: caption is the search box — 1-2 lines that NAME the people/subject in plain words, "
              "then 3-5 hashtags mixing 1-2 broad and 2-3 niche ones; no 'link in bio'.",
    "instagram": "Instagram Reels: first line is a hook that works without the video, one more line of "
                 "context, then at most 5 hashtags (Instagram caps them).",
    "facebook": "Facebook Reels: one or two plain sentences that start a conversation, 2-3 hashtags.",
}


# ── research ───────────────────────────────────────────────────────────────
def search_suggestions(seed: str, *, limit: int = 10) -> list[str]:
    """YouTube autocomplete phrases for ``seed`` — what viewers actually type."""
    seed = (seed or "").strip()
    if not seed:
        return []
    url = ("https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&q="
           + quote(seed))
    try:
        with httpx.Client(timeout=8, headers={"User-Agent": UA}) as c:
            r = c.get(url)
            r.raise_for_status()
            data = json.loads(r.text)
        out = [s for s in (data[1] if len(data) > 1 else []) if isinstance(s, str)]
        return out[:limit]
    except Exception as e:  # noqa: BLE001
        log.debug("suggestions failed for %r: %s", seed, e)
        return []


def top_videos(query: str, *, n: int = 8, shorts: bool = True) -> list[dict]:
    """Titles + views of what currently ranks for ``query`` (no download)."""
    import yt_dlp
    from .sources import ydl_opts
    q = f"{query} shorts" if shorts and "short" not in query.lower() else query
    opts = ydl_opts(extract_flat=True, skip_download=True, playlistend=n)
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            res = ydl.extract_info(f"ytsearch{n}:{q}", download=False) or {}
    except Exception as e:  # noqa: BLE001
        log.debug("top_videos failed for %r: %s", query, e)
        return []
    out = []
    for e in (res.get("entries") or []):
        if not e:
            continue
        out.append({"title": e.get("title") or "", "views": int(e.get("view_count") or 0),
                    "duration": e.get("duration"), "channel": e.get("channel") or e.get("uploader") or "",
                    "url": e.get("url") or e.get("webpage_url") or ""})
    return out


def _phrases(titles: list[str], *, top: int = 12) -> list[str]:
    """Most common 1-2 word phrases across winning titles (minus filler)."""
    grams: Counter = Counter()
    for t in titles:
        toks = [w for w in re.findall(r"[a-z0-9']+", (t or "").lower()) if w not in _STOP and len(w) > 2]
        grams.update(toks)
        grams.update(" ".join(p) for p in zip(toks, toks[1:]))
    return [g for g, c in grams.most_common(top * 2) if c > 1][:top]


def _hashtags_in(titles: list[str]) -> list[str]:
    tags: Counter = Counter()
    for t in titles:
        tags.update(h.lower() for h in re.findall(r"#(\w{2,40})", t or ""))
    return ["#" + h for h, _ in tags.most_common(12) if h != "shorts"]


def research(subject: str, *, extra: list[str] | None = None) -> dict:
    """Search demand + what already wins for ``subject`` (best-effort, never raises)."""
    seeds = [s for s in [subject, *(extra or [])] if s and s.strip()][:3]
    suggestions: list[str] = []
    for s in seeds:
        for q in search_suggestions(s):
            if q not in suggestions:
                suggestions.append(q)
    winners = top_videos(subject, n=8) if subject else []
    titles = [w["title"] for w in winners]
    return {"subject": subject, "suggestions": suggestions[:20],
            "winning_titles": [f"{w['title']} ({w['views']:,} views)" for w in winners[:8]],
            "phrases": _phrases(titles), "hashtags_seen": _hashtags_in(titles)}


# ── writer ─────────────────────────────────────────────────────────────────
def _transcript_text(words: list[dict] | None, limit: int = 1800) -> str:
    txt = " ".join(str(w.get("word", "")) for w in (words or []))
    return re.sub(r"\s+", " ", txt).strip()[:limit]


def _guess_subject(source: dict, transcript: str, theme: str) -> str:
    """A short search subject (who/what) for the research step, via the LLM."""
    title = (source.get("title") or "").strip()
    seed = title or transcript[:200] or theme
    if not seed:
        return ""
    try:
        raw = llm.complete(
            "You extract search subjects. Answer with JSON only.",
            "Give the 2-5 word search phrase a viewer would type to find this clip "
            "(main person/show/game + topic). JSON: {\"subject\": \"...\"}\n\n"
            f"Source title: {title}\nCreator: {source.get('creator', '')}\nTheme: {theme}\n"
            f"Transcript start: {transcript[:500]}",
            max_tokens=80, temperature=0.2, want_json=True)
        data = _json(raw)
        subj = str(data.get("subject") or "").strip()
        if subj:
            return subj[:60]
    except Exception as e:  # noqa: BLE001
        log.debug("subject guess failed: %s", e)
    return " ".join(title.split()[:5]) or theme


def _json(raw: str) -> dict:
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        if m:
            try:
                d = json.loads(m.group(0))
                return d if isinstance(d, dict) else {}
            except ValueError:
                return {}
    return {}


# Tags that carry no search value (or read as spam to the ranking systems).
_JUNK_TAGS = {"shorts", "short", "viral", "viralvideo", "viralshorts", "fyp", "foryou", "foryoupage",
              "trending", "trend", "explore", "explorepage", "reels", "reel", "tiktok", "youtube",
              "subscribe", "like", "follow"}


def _clean_tags(tags: Any, *, limit: int) -> list[str]:
    out: list[str] = []
    for t in (tags or []):
        t = re.sub(r"\s+", " ", str(t)).strip().lstrip("#").strip().lower()
        if (t and t.replace(" ", "") not in _JUNK_TAGS and t not in out and len(t) <= 40):
            out.append(t)
        if len(out) >= limit:
            break
    return out


def _clean_hashtags(tags: Any, *, limit: int, first: str = "") -> list[str]:
    out: list[str] = [first] if first else []
    for t in (tags or []):
        t = re.sub(r"[^\w]", "", str(t).lstrip("#")).lower()
        if not t or t in _JUNK_TAGS:
            continue
        h = "#" + t
        if h not in out:
            out.append(h)
        if len(out) >= limit:
            break
    return out


def _strip_hashtags(text: str) -> str:
    """Caption text without inline #tags — they travel in the hashtags list and
    the publisher appends them once (otherwise they show up twice)."""
    lines = []
    for line in (text or "").splitlines():
        cleaned = re.sub(r"(?<!\w)#\w+", "", line)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines).strip()


def write_package(*, transcript_words: list[dict] | None = None, source: dict | None = None,
                  theme: str = "", news: list[str] | None = None, channel: dict | None = None,
                  platforms: list[str] | None = None, do_research: bool = True,
                  credit: str = "", fmt: str = "short") -> dict:
    """Titles / captions / tags for each platform, plus an on-screen hook.

    Returns::

        {"subject", "hook", "research": {...},
         "youtube":   {"title", "description", "tags": [...], "hashtags": [...]},
         "tiktok":    {"caption", "hashtags": [...]},
         "instagram": {"caption", "hashtags": [...]},
         "facebook":  {"caption", "hashtags": [...]}}
    """
    source = source or {}
    platforms = platforms or ["youtube", "tiktok", "instagram", "facebook"]
    transcript = _transcript_text(transcript_words)
    subject = _guess_subject(source, transcript, theme)
    rs = research(subject, extra=[theme] if theme else None) if do_research and subject else {}

    rules = "\n".join(f"- {PLATFORM_RULES[p]}" for p in platforms if p in PLATFORM_RULES)
    long_form = fmt == "long"
    brief = {
        "clip_transcript": transcript,
        "source_title": source.get("title", ""),
        "source_description": (source.get("description") or "")[:600],
        "source_creator": source.get("creator", ""),
        "source_platform": source.get("platform", ""),
        "theme": theme,
        "news_context": (news or [])[:8],
        "channel": channel or {},
        "research": rs,
    }
    yt_shape = ('"youtube": {"title": "...", "description": "...", "tags": ["..."], "hashtags": ["#..."]}')
    shapes = [yt_shape] + [f'"{p}": {{"caption": "...", "hashtags": ["#..."]}}'
                           for p in platforms if p != "youtube"]
    prompt = (
        f"Write the publishing package for this {'long-form video' if long_form else 'short vertical clip'}.\n"
        "Ground every claim in the transcript / source / news below — never invent events, names or numbers. "
        "Do NOT add drama the material does not state (cheating, beef, arrest, scandal, 'exposed', 'caught').\n"
        "The transcript is machine-made and can misspell names: take the spelling of people, channels and "
        "places from the source title, the creator and the news, never from the transcript.\n"
        "On a Twitch or Kick clip the source creator IS the streamer on screen: name them in the title "
        "(people search for the streamer). Names heard in the audio may be game characters or chat users.\n"
        "Use the research: put a real searched phrase (from suggestions or winning titles) in the YouTube "
        "title and tags; mirror the format of the winning titles without copying them.\n"
        f"Platform rules:\n{rules}\n"
        + (f"Always include this credit line at the end of every caption/description: {credit}\n" if credit else "")
        + "Also give a 3-6 word on-screen HOOK that makes someone stop scrolling (no emojis).\n\n"
        "Answer with JSON only, exactly this shape:\n"
        "{\"subject\": \"...\", \"hook\": \"...\", " + ", ".join(shapes) + "}\n\n"
        f"BRIEF:\n{json.dumps(brief, ensure_ascii=False, indent=1)[:7000]}"
    )
    data: dict = {}
    try:
        raw = llm.complete(
            "You are a short-form video SEO editor. You write titles and captions that real people "
            "search for, honest to what the clip shows. Output strict JSON.",
            prompt, max_tokens=1400, temperature=0.5, want_json=True)
        data = _json(raw)
    except Exception as e:  # noqa: BLE001
        log.warning("metadata writer failed: %s", e)

    return _normalise(data, platforms=platforms, subject=subject, research=rs, source=source,
                      transcript=transcript, credit=credit, long_form=long_form)


def _normalise(data: dict, *, platforms: list[str], subject: str, research: dict, source: dict,
               transcript: str, credit: str, long_form: bool) -> dict:
    """Make the model's answer safe to post: lengths, counts, credit, fallbacks."""
    fallback_title = (source.get("title") or subject or transcript[:60] or "Watch this").strip()
    hook = str(data.get("hook") or "").strip()[:48] or " ".join(fallback_title.split()[:5])
    out: dict[str, Any] = {"subject": str(data.get("subject") or subject or ""), "hook": hook,
                           "research": research}
    yt = data.get("youtube") if isinstance(data.get("youtube"), dict) else {}
    title = re.sub(r"\s+", " ", _strip_hashtags(str(yt.get("title") or fallback_title))).strip()
    title = title[: (95 if long_form else 90)] or fallback_title[:90]
    desc = _strip_hashtags(str(yt.get("description") or ""))
    yt_tags = _clean_tags(list(yt.get("tags") or []) + research.get("suggestions", [])[:6], limit=15)
    yt_hash = _clean_hashtags(yt.get("hashtags") or research.get("hashtags_seen", []),
                              limit=5, first="" if long_form else "#shorts")
    if credit and credit not in desc:
        desc = (desc + "\n\n" + credit).strip()
    out["youtube"] = {"title": title, "description": desc[:4500], "tags": yt_tags, "hashtags": yt_hash}

    caps = {"tiktok": 5, "instagram": 5, "facebook": 3}
    for p in platforms:
        if p == "youtube":
            continue
        d = data.get(p) if isinstance(data.get(p), dict) else {}
        cap = _strip_hashtags(str(d.get("caption") or title))
        if credit and credit not in cap:
            cap = (cap + "\n" + credit).strip()
        out[p] = {"caption": cap[:2000],
                  "hashtags": _clean_hashtags(d.get("hashtags") or yt_hash[1:], limit=caps.get(p, 5))}
    return out


def post_fields(package: dict, platform: str) -> dict:
    """{title, caption, hashtags, tags} for one SocialPost from a package.

    For YouTube the hashtags stay hashtags (they go into the description) and the
    search phrases travel separately as ``tags`` (the API's tags field)."""
    p = (platform or "").lower()
    yt = package.get("youtube") or {}
    if p in ("youtube", "shorts", "yt"):
        return {"title": yt.get("title", ""), "caption": yt.get("description", ""),
                "hashtags": list(yt.get("hashtags") or []), "tags": list(yt.get("tags") or [])}
    d = package.get(p) or {}
    return {"title": yt.get("title", "") or package.get("hook", ""),
            "caption": d.get("caption", "") or yt.get("description", ""),
            "hashtags": list(d.get("hashtags") or []), "tags": []}
