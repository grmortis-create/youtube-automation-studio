"""AI helpers the editor calls directly — the "ask an AI" button behind every field.

The pipeline already uses an LLM to write a script in one shot. What the editing
screen needs is different: small, fast, targeted asks that return options a person
picks between. Five titles. A sharper hook. A description with chapters. Three
thumbnail concepts.

Every helper here is synchronous and returns plain data, so an endpoint can answer
in one round trip without a job. All of them go through
:func:`app.providers.llm.complete`, which walks the whole provider chain, so a
single dead backend never turns into a dead button.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlmodel import select

from ..db import session_scope
from ..knowledge import playbook
from ..models import Channel, Script, Video
from ..providers import llm

log = logging.getLogger("ai_assist")


class AssistError(RuntimeError):
    """The model could not produce a usable answer."""


# ── prompt scaffolding ────────────────────────────────────────────────────
def _system(role: str) -> str:
    return (f"You are the {role} for a YouTube channel that has to win on the 2026 "
            "algorithm. You are precise, concrete and allergic to filler. "
            "You never use clickbait that the video does not pay off.")


def _ask_json(system: str, prompt: str, *, max_tokens: int = 900,
              temperature: float = 0.9) -> dict:
    """Ask for JSON and get a dict back, or raise with the model's own words."""
    raw = llm.complete(system, prompt, max_tokens=max_tokens,
                       temperature=temperature, want_json=True)
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        # Some backends still wrap or pad the object; take the outermost braces.
        m = re.search(r"\{.*\}", raw or "", re.S)
        if not m:
            raise AssistError(f"the model did not return JSON: {str(raw)[:180]}")
        try:
            data = json.loads(m.group(0))
        except ValueError as e:
            raise AssistError(f"the model returned broken JSON: {e}") from e
    if not isinstance(data, dict):
        raise AssistError("the model returned JSON that was not an object")
    return data


def _context(vid: int | None = None, cid: int | None = None) -> dict[str, Any]:
    """Everything the model needs to know about what it is working on."""
    out: dict[str, Any] = {}
    with session_scope() as s:
        v = s.get(Video, vid) if vid else None
        if v:
            out["video"] = {"title": v.title, "topic": v.topic, "hook": v.hook,
                            "format": v.fmt, "duration_sec": round(v.duration_sec or 0),
                            "description": (v.description or "")[:600],
                            "tags": v.tags}
            cid = cid or v.channel_id
            sc = s.exec(select(Script).where(Script.video_id == vid)
                        .order_by(Script.id.desc())).first()  # type: ignore[union-attr]
            if sc:
                out["script"] = {
                    "hook": sc.hook,
                    "sections": [{"heading": x.get("heading", ""),
                                  "narration": (x.get("narration", "") or "")[:400]}
                                 for x in (sc.sections or [])],
                }
        c = s.get(Channel, cid) if cid else None
        if c:
            out["channel"] = {"name": c.name, "niche": c.niche, "concept": c.concept,
                              "persona": c.persona, "visual_style": c.visual_style,
                              "audience": c.target_audience}
    return out


def _brief(ctx: dict[str, Any]) -> str:
    return json.dumps(ctx, ensure_ascii=False, indent=1)[:6000]


def _strings(data: dict, *keys: str, limit: int = 12) -> list[str]:
    """Pull a list of strings out of whichever key the model chose to use."""
    for k in keys:
        val = data.get(k)
        if isinstance(val, list) and val:
            out = []
            for item in val:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
                elif isinstance(item, dict):
                    for kk in ("title", "text", "tag", "idea", "value", "name"):
                        if isinstance(item.get(kk), str):
                            out.append(item[kk].strip())
                            break
            if out:
                return out[:limit]
    return []


# ── the helpers ───────────────────────────────────────────────────────────
def titles(vid: int, n: int = 6) -> list[str]:
    """Title options engineered against the playbook's CTR rules."""
    ctx = _context(vid)
    data = _ask_json(
        _system("title writer"),
        f"{playbook.title_directives()}\n\n"
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        f"Write {n} title options. Each must front-load the keyword in the first 45 "
        "characters, promise something the script actually delivers, and differ from "
        'the others in ANGLE, not wording.\n'
        'Reply as JSON: {"titles": ["...", "..."]}',
        max_tokens=700)
    out = _strings(data, "titles", "options", "items", limit=n)
    if not out:
        raise AssistError("the model returned no titles")
    return out


def hooks(vid: int, n: int = 4) -> list[str]:
    """Alternative openings — the first 3 seconds decide the whole video."""
    ctx = _context(vid)
    data = _ask_json(
        _system("retention editor"),
        f"{playbook.script_directives(ctx.get('video', {}).get('format', 'long'))}\n\n"
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        f"Write {n} alternative opening lines. Each must land the hook inside 3 "
        "seconds (about 12 spoken words), state the stakes, and open a loop the "
        "video closes. No greeting, no channel name, no 'in this video'.\n"
        'Reply as JSON: {"hooks": ["...", "..."]}',
        max_tokens=600)
    out = _strings(data, "hooks", "options", "items", limit=n)
    if not out:
        raise AssistError("the model returned no hooks")
    return out


def description(vid: int) -> dict[str, Any]:
    """A full YouTube description: summary, chapters, CTA."""
    ctx = _context(vid)
    secs = (ctx.get("script") or {}).get("sections") or []
    data = _ask_json(
        _system("YouTube SEO writer"),
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        "Write the YouTube description.\n"
        "- The first 2 lines must restate the promise and carry the main keyword "
        "(they are all most viewers see).\n"
        "- Then a short paragraph of context.\n"
        f"- Then chapters, one per scene, in order ({len(secs)} scenes). Use 0:00 for "
        "the first. Estimate the rest from scene order.\n"
        "- End with a two-sided debate question that invites comments.\n"
        'Reply as JSON: {"description": "the full text", '
        '"chapters": [{"time": "0:00", "label": "..."}], "cta": "the question"}',
        max_tokens=1400, temperature=0.7)
    text = data.get("description")
    if not isinstance(text, str) or not text.strip():
        raise AssistError("the model returned no description")
    return {"description": text.strip(),
            "chapters": data.get("chapters") or [],
            "cta": data.get("cta") or ""}


def tags(vid: int, n: int = 15) -> dict[str, list[str]]:
    """Search tags plus hashtags."""
    ctx = _context(vid)
    data = _ask_json(
        _system("YouTube SEO strategist"),
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        f"Give {n} search tags a real viewer would type, ordered from most to least "
        "specific, plus 3 hashtags. Lower case. No hash in the tags.\n"
        'Reply as JSON: {"tags": ["..."], "hashtags": ["#..."]}',
        max_tokens=500, temperature=0.6)
    return {"tags": _strings(data, "tags", limit=n),
            "hashtags": [h if h.startswith("#") else f"#{h}"
                         for h in _strings(data, "hashtags", limit=5)]}


def thumbnail_ideas(vid: int, n: int = 3) -> list[dict[str, str]]:
    """Concepts for the thumbnail: what it shows, and the 0-3 words on it."""
    ctx = _context(vid)
    data = _ask_json(
        _system("thumbnail art director"),
        f"{playbook.thumbnail_directives()}\n\n"
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        f"Give {n} thumbnail concepts. For each: an image prompt describing ONE focal "
        "subject in a high-contrast frame, and at most 3 words of overlay text that "
        "add NEW information the title does not already say.\n"
        'Reply as JSON: {"ideas": [{"prompt": "...", "text": "...", "why": "..."}]}',
        max_tokens=800)
    ideas = data.get("ideas")
    out: list[dict[str, str]] = []
    if isinstance(ideas, list):
        for it in ideas[:n]:
            if isinstance(it, dict) and it.get("prompt"):
                out.append({"prompt": str(it["prompt"]),
                            "text": str(it.get("text", ""))[:40],
                            "why": str(it.get("why", ""))})
    if not out:
        raise AssistError("the model returned no thumbnail ideas")
    return out


def ideas(cid: int, n: int = 8, brief: str = "") -> list[dict[str, str]]:
    """Video ideas for a channel — the blank-page cure."""
    ctx = _context(cid=cid)
    extra = f"\nThe user also asked for: {brief}\n" if brief.strip() else ""
    data = _ask_json(
        _system("channel strategist"),
        f"{playbook.research_directives()}\n\n"
        f"THIS CHANNEL:\n{_brief(ctx)}{extra}\n\n"
        f"Propose {n} video ideas. Each needs a working title, one line on why it "
        "earns the click, and the single emotional promise it makes. Vary the angle; "
        "no two may be the same idea reworded.\n"
        'Reply as JSON: {"ideas": [{"title": "...", "why": "...", "promise": "..."}]}',
        max_tokens=1500, temperature=1.0)
    raw = data.get("ideas")
    out: list[dict[str, str]] = []
    if isinstance(raw, list):
        for it in raw[:n]:
            if isinstance(it, dict) and it.get("title"):
                out.append({"title": str(it["title"]), "why": str(it.get("why", "")),
                            "promise": str(it.get("promise", ""))})
            elif isinstance(it, str):
                out.append({"title": it, "why": "", "promise": ""})
    if not out:
        raise AssistError("the model returned no ideas")
    return out


def rewrite(text: str, instruction: str, *, context_vid: int | None = None) -> str:
    """Rewrite any passage under a free-text instruction."""
    if not text.strip():
        raise AssistError("there is nothing to rewrite")
    ctx = _context(context_vid) if context_vid else {}
    brief = f"\nFor context, the video so far:\n{_brief(ctx)}\n" if ctx else ""
    out = llm.complete(
        _system("script editor"),
        f"Rewrite the passage below.\n\nINSTRUCTION: {instruction}\n{brief}\n"
        f"PASSAGE:\n\"\"\"\n{text}\n\"\"\"\n\n"
        "Reply with the rewritten passage only. No preamble, no quotes, no notes.",
        max_tokens=max(400, len(text.split()) * 3), temperature=0.85)
    out = (out or "").strip().strip('"')
    if not out:
        raise AssistError("the model returned nothing")
    return out


def visual_prompts(vid: int) -> list[dict[str, Any]]:
    """A fresh image prompt for every scene, written as one coherent look."""
    ctx = _context(vid)
    secs = (ctx.get("script") or {}).get("sections") or []
    if not secs:
        raise AssistError("this video has no script yet")
    data = _ask_json(
        _system("cinematographer"),
        f"THIS VIDEO:\n{_brief(ctx)}\n\n"
        f"Write one image prompt per scene, {len(secs)} in total, in order. They must "
        "read as ONE film: the same palette, lens and lighting throughout, with the "
        "subject changing per scene. Each prompt is a single sentence naming a "
        "concrete subject — never an abstract idea.\n"
        'Reply as JSON: {"prompts": ["...", "..."]}',
        max_tokens=1600, temperature=0.85)
    prompts = _strings(data, "prompts", "visuals", "items", limit=len(secs))
    if not prompts:
        raise AssistError("the model returned no prompts")
    return [{"index": i, "visual_prompt": p} for i, p in enumerate(prompts)]


def provider_status() -> dict[str, Any]:
    """Which brain is answering right now — shown in the UI so it is never a mystery."""
    active = llm.chain(include_template=False)
    return {"chain": [p.name for p in active],
            "primary": active[0].name if active else None,
            "last_used": llm.last_used(),
            "degraded": not active}
