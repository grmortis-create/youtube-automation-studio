"""Free, dependency-light LIVE AI-news service for an AI-news YouTube channel.

Fetches CURRENT artificial-intelligence headlines from public, key-less sources
(Google News RSS, TechCrunch / The Verge / VentureBeat / Ars Technica feeds,
Hacker News via Algolia, Reddit JSON), ranks the hottest stories by clustering
near-duplicate headlines across outlets, and exposes helpers to ground an LLM
script (`news_digest`) and to fetch real article text + Open-Graph images.

Hard rule: this module NEVER raises. Every network call is wrapped; on any
failure helpers return ``[]`` / ``None`` / ``""``. Stdlib + httpx only — no
feedparser, no bs4.
"""
from __future__ import annotations

import httpx
import logging
import re
import html
from urllib.parse import quote, urljoin
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

log = logging.getLogger("news")

UA = "Mozilla/5.0 (compatible; YT-Automation-Studio/1.0)"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_SCRIPT_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_OG_RE = re.compile(
    r'<meta[^>]+(?:property|name)\s*=\s*["\'](?:og:image(?::url)?|twitter:image(?::src)?)["\']'
    r'[^>]*content\s*=\s*["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_OG_RE2 = re.compile(
    r'<meta[^>]+content\s*=\s*["\']([^"\']+)["\'][^>]*'
    r'(?:property|name)\s*=\s*["\'](?:og:image(?::url)?|twitter:image(?::src)?)["\']',
    re.IGNORECASE,
)

GOOGLE_QUERIES = ["artificial intelligence", "OpenAI", "Anthropic Claude",
                  "Google Gemini AI", "new AI model"]

RSS_FEEDS = [
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("The Verge", "https://www.theverge.com/ai-artificial-intelligence/rss/index.xml"),
    ("VentureBeat", "https://venturebeat.com/category/ai/feed/"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
]

ENTITIES = ["OpenAI", "Anthropic", "Claude", "ChatGPT", "GPT-5", "GPT", "Gemini",
            "Google", "DeepMind", "Meta", "Llama", "Microsoft", "Copilot", "Nvidia",
            "xAI", "Grok", "Mistral", "Perplexity", "Apple", "Amazon", "Hugging Face",
            "Stability", "Midjourney", "Sora", "Runway"]

_STOP = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or", "is", "are",
         "as", "at", "by", "with", "its", "new", "ai", "this", "that", "from", "has",
         "was", "it", "be", "will", "now", "how", "why", "what", "you", "your"}


def available() -> bool:
    return True


def _client() -> httpx.Client:
    return httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA})


def _strip_html(s: str) -> str:
    try:
        return _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", s or ""))).strip()
    except Exception:  # noqa: BLE001
        return ""


def _ln(tag: str) -> str:
    return (tag or "").split("}")[-1].lower()


def _parse_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    raw = raw.strip()
    fmts = ["%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
            "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S.%f%z",
            "%Y-%m-%d %H:%M:%S", "%a, %d %b %Y %H:%M %z"]
    for f in fmts:
        try:
            dt = datetime.strptime(raw, f)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:  # noqa: BLE001
            continue
    try:  # last resort: ISO-ish with trailing Z
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def _entity(title: str) -> str:
    t = title or ""
    low = t.lower()
    for e in ENTITIES:
        if e.lower() in low:
            return e
    caps = re.findall(r"\b([A-Z][a-zA-Z0-9]+)\b", t)
    if caps:
        return " ".join(caps[:2])
    return "AI"


def _mk(title: str, url: str, summary: str = "", source: str = "", published: datetime | None = None,
        points: int = 0, image: str | None = None) -> dict | None:
    title = _strip_html(title)
    if not title or not url:
        return None
    iso = (published or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    return {"title": title, "summary": _strip_html(summary), "url": url.strip(),
            "source": source or "", "published": iso, "image": image,
            "points": int(points or 0), "score": 0.0, "entity": _entity(title),
            "sources": [source] if source else []}


def _fetch_rss(url: str, default_source: str) -> list[dict]:
    out: list[dict] = []
    try:
        with _client() as c:
            r = c.get(url)
            r.raise_for_status()
            root = ET.fromstring(r.content)
    except Exception as e:  # noqa: BLE001
        log.debug("rss fetch failed %s: %s", url, e)
        return out
    try:
        for el in root.iter():
            if _ln(el.tag) not in ("item", "entry"):
                continue
            title = link = desc = date = src = ""
            for ch in el:
                name = _ln(ch.tag)
                if name == "title":
                    title = (ch.text or "").strip()
                elif name == "link":
                    href = ch.attrib.get("href")
                    link = (href or ch.text or "").strip()
                elif name in ("description", "summary", "content", "encoded"):
                    if not desc:
                        desc = ch.text or ""
                elif name in ("pubdate", "published", "updated", "date"):
                    if not date:
                        date = (ch.text or "").strip()
                elif name == "source":
                    src = (ch.text or "").strip()
            it = _mk(title, link, desc, src or default_source, _parse_date(date))
            if it:
                out.append(it)
    except Exception as e:  # noqa: BLE001
        log.debug("rss parse failed %s: %s", url, e)
    return out


def _fetch_google() -> list[dict]:
    out: list[dict] = []
    for q in GOOGLE_QUERIES:
        url = (f"https://news.google.com/rss/search?q={quote(q)}%20when:4d"
               "&hl=en-US&gl=US&ceid=US:en")
        out.extend(_fetch_rss(url, "Google News"))
    return out


def _fetch_hn() -> list[dict]:
    out: list[dict] = []
    try:
        with _client() as c:
            r = c.get("https://hn.algolia.com/api/v1/search_by_date"
                      "?query=AI&tags=story&hitsPerPage=40")
            r.raise_for_status()
            data = r.json()
        for h in data.get("hits", []):
            url = h.get("url")
            if not url:
                continue
            ts = h.get("created_at_i")
            dt = datetime.fromtimestamp(ts, timezone.utc) if ts else None
            it = _mk(h.get("title") or "", url, "", "Hacker News", dt,
                     points=h.get("points") or 0)
            if it:
                out.append(it)
    except Exception as e:  # noqa: BLE001
        log.debug("hn fetch failed: %s", e)
    return out


def _fetch_reddit() -> list[dict]:
    out: list[dict] = []
    try:
        with _client() as c:
            r = c.get("https://www.reddit.com/r/artificial/top.json?t=week&limit=30")
            r.raise_for_status()
            data = r.json()
        for child in data.get("data", {}).get("children", []):
            d = child.get("data", {})
            url = d.get("url") or ""
            thumb = d.get("thumbnail") or ""
            img = thumb if thumb.startswith("http") else None
            ts = d.get("created_utc")
            dt = datetime.fromtimestamp(ts, timezone.utc) if ts else None
            it = _mk(d.get("title") or "", url, "", "Reddit r/artificial", dt,
                     points=d.get("ups") or 0, image=img)
            if it:
                out.append(it)
    except Exception as e:  # noqa: BLE001
        log.debug("reddit fetch failed: %s", e)
    return out


def fetch_items(hours: int = 96, limit: int = 60) -> list[dict]:
    items: list[dict] = []
    for fn in (_fetch_google, _fetch_hn, _fetch_reddit):
        try:
            items.extend(fn())
        except Exception as e:  # noqa: BLE001
            log.debug("source failed: %s", e)
    for name, url in RSS_FEEDS:
        try:
            items.extend(_fetch_rss(url, name))
        except Exception as e:  # noqa: BLE001
            log.debug("feed %s failed: %s", name, e)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(1, hours))
    kept: list[dict] = []
    seen_urls: set[str] = set()
    for it in items:
        u = it.get("url", "")
        if u in seen_urls:
            continue
        seen_urls.add(u)
        dt = _parse_date(it.get("published"))
        if dt is not None and dt < cutoff:
            continue
        kept.append(it)

    kept.sort(key=lambda x: x.get("published", ""), reverse=True)
    return kept[:max(0, limit)]


def _norm_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if len(w) > 2 and w not in _STOP}


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _recency_boost(published: str) -> float:
    dt = _parse_date(published)
    if dt is None:
        return 0.0
    age_h = (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    if age_h <= 24:
        return 5.0 * (1.0 - age_h / 24.0)
    return 0.0


def top_stories(n: int = 7, hours: int = 96) -> list[dict]:
    items = fetch_items(hours=hours, limit=80)
    clusters: list[dict] = []  # each: {"items":[...], "tokens":set, "entity":str}
    for it in items:
        toks = _norm_tokens(it.get("title", ""))
        ent = it.get("entity", "AI")
        placed = False
        for cl in clusters:
            ov = _overlap(toks, cl["tokens"])
            same_ent = ent != "AI" and ent == cl["entity"]
            if ov > 0.55 or (same_ent and ov > 0.4):
                cl["items"].append(it)
                cl["tokens"] |= toks
                placed = True
                break
        if not placed:
            clusters.append({"items": [it], "tokens": set(toks), "entity": ent})

    stories: list[dict] = []
    for cl in clusters:
        members = cl["items"]
        best = max(members, key=lambda m: (len(m.get("summary", "")), bool(m.get("image"))))
        story = dict(best)
        srcs: list[str] = []
        for m in members:
            for s in (m.get("sources") or [m.get("source", "")]):
                if s and s not in srcs:
                    srcs.append(s)
        story["sources"] = srcs
        urls: list[str] = []
        for m in members:
            mu = (m.get("url") or "").strip()
            if mu and mu not in urls:
                urls.append(mu)
        urls.sort(key=lambda u: "news.google." in u)   # direct publishers first, Google last
        story["urls"] = urls
        story["points"] = max((m.get("points", 0) for m in members), default=0)
        if not story.get("image"):
            for m in members:
                if m.get("image"):
                    story["image"] = m["image"]
                    break
        story["score"] = round(
            len(srcs) * 3 + min(story["points"], 500) / 50
            + _recency_boost(story.get("published", "")), 3)
        stories.append(story)

    stories.sort(key=lambda s: s.get("score", 0.0), reverse=True)
    return stories[:max(0, n)]


def news_digest(stories: list[dict]) -> str:
    lines: list[str] = []
    for i, s in enumerate(stories[:12], 1):
        title = s.get("title", "")
        summary = (s.get("summary") or "")[:200]
        srcs = ", ".join((s.get("sources") or [])[:3])
        lines.append(f"{i}. {title} — {summary} (sources: {srcs})")
    return "\n".join(lines)


def article_text(url: str, max_chars: int = 4000) -> str:
    if not url:
        return ""
    try:
        with _client() as c:
            r = c.get(url)
            r.raise_for_status()
            body = r.text
        body = _SCRIPT_RE.sub(" ", body)
        text = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", body))).strip()
        return text[:max(0, max_chars)]
    except Exception as e:  # noqa: BLE001
        log.debug("article_text failed %s: %s", url, e)
        return ""


def og_image(url: str, out_path: str) -> str | None:
    if not url or not out_path:
        return None
    try:
        with _client() as c:
            r = c.get(url)
            r.raise_for_status()
            m = _OG_RE.search(r.text) or _OG_RE2.search(r.text)
            if not m:
                return None
            img_url = urljoin(str(r.url), html.unescape(m.group(1).strip()))
            ir = c.get(img_url)
            ir.raise_for_status()
            ctype = ir.headers.get("content-type", "")
            if not ctype.lower().startswith("image/") or len(ir.content) <= 5000:
                return None
            with open(out_path, "wb") as f:
                f.write(ir.content)
        return out_path
    except Exception as e:  # noqa: BLE001
        log.debug("og_image failed %s: %s", url, e)
        return None


# ── real article images (download the actual photos we're talking about) ───
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r'(srcset|data-srcset|src|data-src|data-original|data-lazy-src)\s*=\s*["\']([^"\']+)["\']',
                      re.IGNORECASE)
# url fragments that signal junk (logos, icons, ads, trackers, sprites…)
_IMG_JUNK = ("logo", "icon", "avatar", "sprite", "favicon", "pixel", "tracking", "advert", "/ads",
             "ads/", "emoji", "badge", "gravatar", "spacer", "blank", "1x1", "share", "placeholder",
             "amazon-adsystem", "doubleclick", "analytics", "data:", ".svg", "author", "byline", "subscribe")


def _img_candidates(html_text: str, base_url: str) -> list[str]:
    """Ordered, de-duplicated absolute image URLs from an article (hero first)."""
    urls: list[str] = []
    for m in _OG_RE.finditer(html_text):
        urls.append(m.group(1))
    for m in _OG_RE2.finditer(html_text):
        urls.append(m.group(1))
    for tag in _IMG_TAG_RE.findall(html_text):
        for attr, val in _ATTR_RE.findall(tag):
            if attr.lower().endswith("srcset"):
                parts = [p.strip().split(" ")[0] for p in val.split(",") if p.strip()]
                if parts:
                    urls.append(parts[-1])          # last = largest in srcset
            else:
                urls.append(val)
    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        u = html.unescape((u or "").strip())
        if not u or any(j in u.lower() for j in _IMG_JUNK):
            continue
        absu = urljoin(base_url, u)
        if absu.lower().startswith("http") and absu not in seen:
            seen.add(absu)
            out.append(absu)
    return out


def _validate_image(data: bytes, min_dim: int) -> tuple[bool, str]:
    """True + file extension if `data` is a real raster image >= min_dim on its
    short side (filters logos/thumbnails). Uses Pillow."""
    try:
        import io
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        w, h = im.size
        if min(w, h) < min_dim:
            return False, ""
        fmt = (im.format or "JPEG").lower()
        return True, (".png" if fmt == "png" else ".webp" if fmt == "webp" else ".jpg")
    except Exception:  # noqa: BLE001
        return False, ""


def article_images(url: str, out_prefix: str, limit: int = 3, min_dim: int = 300) -> list[str]:
    """Download up to `limit` REAL content images from the article at `url`,
    skipping logos/icons/ads and anything smaller than `min_dim` on its short
    side. Returns local file paths (hero first). [] on any failure."""
    if not url:
        return []
    try:
        with _client() as c:
            r = c.get(url)
            r.raise_for_status()
            cands = _img_candidates(r.text, str(r.url))
            saved: list[str] = []
            for iu in cands:
                if len(saved) >= limit:
                    break
                try:
                    ir = c.get(iu)
                    if ir.status_code >= 400:
                        continue
                    ctype = ir.headers.get("content-type", "").lower()
                    if not ctype.startswith("image/") or "svg" in ctype or len(ir.content) < 15000:
                        continue
                    ok, ext = _validate_image(ir.content, min_dim)
                    if not ok:
                        continue
                    path = f"{out_prefix}_{len(saved)}{ext}"
                    with open(path, "wb") as f:
                        f.write(ir.content)
                    saved.append(path)
                except Exception:  # noqa: BLE001
                    continue
            return saved
    except Exception as e:  # noqa: BLE001
        log.debug("article_images failed %s: %s", url, e)
        return []


def best_images(urls: list[str], out_prefix: str, limit: int = 3, min_dim: int = 300) -> list[str]:
    """Collect up to `limit` REAL images for a story by trying ALL its source URLs
    (direct publishers first), combining scraped article images + the og:image.
    Maximises real-image hit-rate when one source (e.g. a Google-News redirect)
    yields nothing. Returns local file paths; [] if none could be downloaded."""
    saved: list[str] = []
    for i, u in enumerate([x for x in (urls or []) if x]):
        if len(saved) >= limit:
            break
        try:
            saved.extend(article_images(u, f"{out_prefix}_{i}", limit - len(saved), min_dim))
        except Exception:  # noqa: BLE001
            pass
        if len(saved) < limit:
            og = og_image(u, f"{out_prefix}_og{i}.jpg")
            if og and og not in saved:
                saved.append(og)
    return saved[:limit]
