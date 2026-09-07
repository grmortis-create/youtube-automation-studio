"""Per-channel YouTube SEO: builds keyword-merged tags, a research-backed
description (with chapters), and hashtags for each video.

Each channel stores its own SEO config in `channel.settings`:
    channel_name, channel_handle, description_template, tags (evergreen),
    hashtags, channel_keywords
Falling back to a generic template when a channel hasn't been configured —
so tags & descriptions are genuinely DIFFERENT per channel.
"""
from __future__ import annotations

_GENERIC_TEMPLATE = (
    "{TITLE}\n\n{HOOK}\n\n▶ Subscribe for more: {CTA}\n\n"
    "In this episode of {CHANNEL_NAME} we break down {TITLE} — the full story, the "
    "evidence, and what it really means.\n\n⏱ Chapters\n{CHAPTERS}\n\n"
    "Keywords: {KEYWORDS}\n\n{HASHTAGS}"
)


def channel_seo(channel) -> dict:
    s = dict((getattr(channel, "settings", None) or {})) if channel else {}
    handle = s.get("channel_handle") or ""
    name = s.get("channel_name") or (getattr(channel, "name", "") if channel else "")
    sub = (f"https://youtube.com/{handle}?sub_confirmation=1" if handle
           else "https://youtube.com/@yourchannel?sub_confirmation=1")
    return {
        "name": name,
        "handle": handle,
        "template": s.get("description_template") or _GENERIC_TEMPLATE,
        "evergreen_tags": [str(t).strip() for t in (s.get("tags") or []) if str(t).strip()],
        "hashtags": [str(h).strip() for h in (s.get("hashtags") or []) if str(h).strip()],
        "sub_link": sub,
        "music_attribution": s.get("music_attribution", ""),
    }


def _fmt_ts(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def build_chapters(sections: list[dict]) -> str:
    """YouTube chapters from section headings + durations. First line is 0:00."""
    lines, t = [], 0.0
    for i, sec in enumerate(sections):
        ts = 0.0 if i == 0 else t
        heading = (sec.get("heading") or f"Part {i + 1}").strip()
        lines.append(f"{_fmt_ts(ts)} {heading}")
        t += float(sec.get("duration") or sec.get("seconds") or 0.0)
    return "\n".join(lines)


def merge_tags(channel, video_tags, *, limit_count: int = 16, limit_chars: int = 300) -> list[str]:
    """Per-video exact-match tags FIRST, then the channel's evergreen tags
    (deduped, lower-cased, length-capped) per the researched tag rules."""
    seo = channel_seo(channel)
    out: list[str] = []
    seen: set[str] = set()
    total = 0

    def add(tag: str) -> None:
        nonlocal total
        t = str(tag).strip().lower()
        if not t or t in seen or len(t) > 30:
            return
        if len(out) >= limit_count or total + len(t) + 1 > limit_chars:
            return
        seen.add(t)
        out.append(t)
        total += len(t) + 1

    for t in (video_tags or []):
        add(t)
    for t in seo["evergreen_tags"]:
        add(t)
    return out


def build_description(channel, script_data: dict, *, chapters_text: str = "",
                      tags: list[str] | None = None) -> str:
    seo = channel_seo(channel)
    title = script_data.get("title", "") or ""
    hook = (script_data.get("hook", "") or "").strip()
    keywords = ", ".join((tags or script_data.get("tags") or [])[:8])
    hashtags = " ".join(seo["hashtags"] or script_data.get("hashtags") or [])
    desc = (seo["template"]
            .replace("{TITLE}", title)
            .replace("{HOOK}", hook)
            .replace("{CTA}", seo["sub_link"])
            .replace("{CHANNEL_NAME}", seo["name"] or "our channel")
            .replace("{CHAPTERS}", chapters_text or "")
            .replace("{KEYWORDS}", keywords)
            .replace("{HASHTAGS}", hashtags))
    if seo.get("music_attribution"):
        desc += "\n\n" + seo["music_attribution"]
    # collapse excessive blank lines
    while "\n\n\n" in desc:
        desc = desc.replace("\n\n\n", "\n\n")
    return desc.strip()
