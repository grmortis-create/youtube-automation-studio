"""ScriptStage — write a viral, retention-engineered script for a video.

Uses a real LLM (Ollama/Gemini/Groq/OpenAI/Anthropic) when available, prompted
with the researched viral playbook + the channel's ACTIVE learned insights so it
APPLIES learnings. Falls back to a rich procedural "What If" generator that still
follows the playbook structure, so the studio produces complete scripts with ZERO
API keys.

Output contract (consumed by Voice → Assets → Assemble → Thumbnail):
  - persists a Script row, updates Video.title/description/tags/hook/topic,
    Video.meta["thumbnail_text"|"thumbnail_prompt"], status=SCRIPTED
  - sets ctx.data["script"] = {hook, sections, description, tags, hashtags, cta, title}
  - a section = {heading, narration, visual_prompt, broll_keywords:[...], seconds}
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from sqlmodel import select

from ..config import settings
from ..db import session_scope
from ..knowledge import playbook
from ..models import Insight, Script, Video, VideoStatus
from ..services import lyrics, news, safety, seo
from .base import PipelineContext, Stage

_WPM = 150  # edge-tts narration pace (measured ~150-157 wpm)

try:
    from ..providers import llm as _llm
except Exception:  # pragma: no cover
    _llm = None

try:
    from .research import _extract_json as _research_extract_json  # reuse robust parser
except Exception:  # pragma: no cover
    _research_extract_json = None

_WPS = 160 / 60.0  # words per second at the target pace
_THUMB_WORDS = ["GONE?", "DAY ONE", "THE END?", "CHAOS", "WHY?", "TOO LATE", "IT BEGINS"]


# ── helpers ──────────────────────────────────────────────────────────────
def _extract_json(raw: str):
    if _research_extract_json:
        try:
            return _research_extract_json(raw)
        except Exception:
            pass
    raw = re.sub(r"^```(json)?|```$", "", raw.strip(), flags=re.M).strip()
    a, b = raw.find("{"), raw.rfind("}")
    if a >= 0 and b > a:
        return json.loads(raw[a:b + 1])
    raise ValueError("no JSON found")


def _scenario(topic: str) -> str:
    t = re.sub(r"^(what if|imagine if|suppose|what would happen if)\s+", "", (topic or "").strip(), flags=re.I)
    return t.rstrip("?.! ").strip() or (topic or "the world changed overnight")


def _seconds(text: str) -> float:
    return round(max(1.0, len(text.split()) / _WPS), 1)


def _section(heading, narration, visual, kw):
    return {"heading": heading, "narration": narration, "visual_prompt": visual,
            "broll_keywords": kw, "seconds": _seconds(narration)}


def _real_llm():
    if not _llm:
        return None
    fn = getattr(_llm, "best_real_llm", None)
    try:
        return fn() if fn else None
    except Exception:
        return None


def _active_insights(channel_id: int | None) -> list[Insight]:
    if not channel_id:
        return []
    with session_scope() as s:
        rows = s.exec(select(Insight).where(Insight.channel_id == channel_id,
                                            Insight.active == True)).all()  # noqa: E712
        for r in rows:
            s.expunge(r)
        return rows


# ── procedural fallback ──────────────────────────────────────────────────
def _template_long(S: str, channel) -> dict:
    Sc = S[0].upper() + S[1:]
    vstyle = (channel.visual_style if channel else "dark cinematic, high-contrast")
    sections = [
        _section("Cold Open",
                 f"What if {S}? It sounds like fiction — but follow the chain of cause and effect and the "
                 f"consequences arrive faster, and hit harder, than almost anyone expects. By the end of this you'll "
                 f"see the one quiet change that decides everything. If you love thought experiments like this, "
                 f"subscribe — a new 'what if' drops every week. Let's run the scenario.",
                 f"cinematic establishing shot, {S}, ominous, {vstyle}", ["establishing", "ominous", "cinematic"]),
        _section("The First Moments",
                 f"In the first seconds, almost nothing seems to change. That calm is the illusion. The instant "
                 f"{S}, the invisible systems we lean on begin to wobble — and the first to notice aren't scientists, "
                 f"they're ordinary people who simply sense that something is wrong. But the real danger is that the "
                 f"warning signs look like nothing at all.",
                 f"tense quiet street, subtle wrongness, {S}, {vstyle}", ["tense", "street", "warning"]),
        _section("The First Hours",
                 f"Within hours the ripple becomes a wave. Because everything is connected, a problem in one place "
                 f"becomes a problem everywhere — therefore the early response matters more than the event itself. "
                 f"And history is brutally clear: we almost never respond fast enough.",
                 f"breaking news desks, crowds checking phones, {S}, {vstyle}", ["breaking news", "crowd", "phones"]),
        _section("The First Days",
                 f"By day three, the shelves are the story. Supply chains assume tomorrow looks like today — but once "
                 f"{S}, that assumption snaps. People stockpile, deliveries stall, and trust starts to thin. The "
                 f"question stops being 'what happened' and becomes 'who can you rely on'.",
                 f"empty supermarket shelves, queues, {S}, {vstyle}", ["empty shelves", "queue", "panic"]),
        _section("Society Reacts",
                 f"Here's where it splits. Some communities pull together and improvise brilliantly; others fracture "
                 f"within a week. The deciding factor isn't resources — it's whether people believe their neighbours "
                 f"will cooperate. That single belief is the line between order and collapse.",
                 f"community helping vs unrest at dusk, {S}, {vstyle}", ["community", "unrest", "cooperation"]),
        _section("The Economy",
                 f"Money is just a shared story, and shared stories are fragile. As {S} reshapes what's scarce, prices "
                 f"detonate, jobs vanish overnight, and entire industries become obsolete in a season — but brand-new "
                 f"ones appear just as fast. The map of who's rich and who's poor gets redrawn from scratch.",
                 f"stock tickers crashing, abandoned office, {S}, {vstyle}", ["markets", "crash", "money"]),
        _section("The Planet",
                 f"Now zoom out to the planet itself. {Sc} doesn't just change human lives; it nudges the physical "
                 f"systems underneath them — climate, oceans, the food web. And nature doesn't negotiate. A small push "
                 f"in the wrong place can echo for decades.",
                 f"sweeping aerial of changed landscapes, {S}, {vstyle}", ["aerial", "nature", "landscape"]),
        _section("Your Daily Life",
                 f"Strip away the headlines and ask the only question that really lands: what happens to your "
                 f"morning? Your commute, your fridge, your phone, the people you love. Because {S} wouldn't be a "
                 f"story on a screen — it would be the texture of every ordinary hour. Send this to the person you'd "
                 f"want beside you if it happened.",
                 f"intimate close-up of an ordinary home at risk, {S}, {vstyle}", ["home", "personal", "everyday"]),
        _section("Technology & Infrastructure",
                 f"Our world runs on invisible scaffolding — power grids, the internet, GPS, water. Most of it is held "
                 f"together by assumptions that {S} would quietly break. Therefore the lights, the maps and the money "
                 f"all depend on a handful of systems that were never designed for this.",
                 f"power grid and server rooms going dark, {S}, {vstyle}", ["grid", "internet", "infrastructure"]),
        _section("The Twist",
                 f"And here's the part nobody predicts. The obvious disaster isn't the real story — the real turning "
                 f"point is how fast humans adapt when there's no other choice. Within a single generation, {S} stops "
                 f"being a catastrophe and becomes the new normal. The scariest idea isn't that everything changes — "
                 f"it's how quickly we'd stop noticing.",
                 f"hopeful rebuilt world, sunrise, {S}, {vstyle}", ["rebuild", "adapt", "sunrise"]),
        _section("Which Side Are You On",
                 f"So here's the real question: would humanity adapt and survive {S} — or would it be the beginning of "
                 f"the end? Team Adapt or Team Collapse — tell me which side you're on in the comments, and exactly "
                 f"why. If this rewired how you see the world, hit like, and tap the playlist: the next scenario is "
                 f"even wilder.",
                 f"split-screen survive vs collapse, {S}, {vstyle}", ["debate", "two sides", "finale"]),
    ]
    return sections


def _topic_keywords(S: str) -> list[str]:
    """Concrete searchable nouns drawn from the topic itself (for on-topic imagery)."""
    stop = {"what", "really", "the", "of", "and", "with", "that", "this", "into", "your", "does",
            "could", "would", "deepest", "parts", "lives", "happens", "before", "after", "every"}
    words = [w for w in re.findall(r"[a-zA-Z]{4,}", S or "") if w.lower() not in stop]
    return words[:3] or [S or "mystery"]


def _template_short(S: str, channel) -> list[dict]:
    """Topic-GENERAL fallback short (works for any niche — mystery/curiosity framing,
    references the actual topic, and uses topic-derived keywords so imagery matches)."""
    vstyle = (channel.visual_style if channel else "dark cinematic, high-contrast")
    Sc = (S[:1].upper() + S[1:]) if S else "This"
    kw = _topic_keywords(S)
    sections = [
        _section("Hook", f"Here's what almost nobody knows about {S}.",
                 f"{S}, intriguing, {vstyle}", kw),
        _section("Setup", "It seems simple at first — but the truth is far stranger.",
                 f"{S}, mysterious, {vstyle}", kw),
        _section("Payoff", f"What's really going on with {S} changes everything.",
                 f"{S}, dramatic reveal, {vstyle}", kw),
        _section("Loop", f"So — {Sc}? Drop your take below, then watch again.",
                 f"{S}, {vstyle}", kw),
    ]
    return sections


def _template_script(topic: str, fmt: str, channel) -> dict:
    S = _scenario(topic)
    Sc = S[0].upper() + S[1:]
    sections = _template_short(S, channel) if fmt == "short" else _template_long(S, channel)
    title = topic if topic.lower().startswith("what if") else f"What If {Sc}?"
    hook = sections[0]["narration"]
    thumb = _THUMB_WORDS[abs(hash(S)) % len(_THUMB_WORDS)]
    kw = [w for w in re.findall(r"[a-zA-Z]+", S) if len(w) > 3][:6]
    tags = ["what if", "what if scenario", "hypothetical", "explained", "sci fi",
            (channel.niche if channel else "what if")] + kw
    hashtags = ["#whatif", "#hypothetical", "#shorts" if fmt == "short" else "#documentary"]
    cta = sections[-1]["narration"]
    chapters = "\n".join(f"• {s['heading']}" for s in sections)
    description = (f"{hook}\n\nWhich side are you on? Drop your theory in the comments.\n\n"
                   f"{' '.join(hashtags)}\n\nIn this episode:\n{chapters}")
    return {
        "title": title,
        "title_options": [title, f"{Sc}: What Really Happens", f"What If {Sc}? (It's Worse Than You Think)",
                          f"{Sc} — Hour by Hour", f"The Truth About: {Sc}"],
        "hook": hook,
        "sections": sections,
        "description": description,
        "tags": tags[:15],
        "hashtags": hashtags,
        "cta": cta,
        "thumbnail_text": thumb,
        "thumbnail_prompt": f"{S}, dramatic cinematic movie poster, single bold focal subject, "
                            f"ultra high contrast, ominous lighting, vivid, no text",
        "model_used": "template",
    }


# ── LLM path (chunked for long-form so the response never truncates) ─────
def _compact_rules(fmt: str) -> str:
    if fmt == "short":
        return ("VIRAL SHORT RULES: first frame = the most arresting moment; 0-3s curiosity gap; 1-3 word energy; "
                "deliver the payoff by ~65%; the LAST line must equal the FIRST line for a seamless loop; "
                "end with a comment-bait question.")
    return ("VIRAL LONG-FORM RULES: cold-open the premise AS the hook in the first 2-3s (zero preamble); keep at least "
            "one open loop live at all times; micro-payoff every 20-40s; but/therefore momentum (never flat 'and then'); "
            "re-hook the stakes around 30s; hold the single biggest payoff for the final third; ~150 spoken words/min; "
            "close with a TWO-SIDED debate question to drive comments. Avoid medical/financial advice, recent real "
            "crimes, and copyrighted material.")


def _llm_short(provider, topic, niche, persona, insight_txt) -> dict | None:
    sysb = (f"You are a viral YouTube Shorts scriptwriter for the niche '{niche}'. Narrator persona: {persona}. "
            f"{_compact_rules('short')} Output ONLY valid JSON, no markdown." + insight_txt)
    prompt = (f"Write a 15-30 second Short that actually ANSWERS and PAYS OFF this exact topic: \"{topic}\". "
              f"Use 3-5 sections with a CONCRETE, specific payoff (real facts/details about the topic — never vague "
              f"filler). Each section's broll_keywords MUST be 2 CONCRETE, SEARCHABLE nouns that literally depict the "
              f"topic (e.g. deep ocean → 'anglerfish','ocean trench'). Return STRICT JSON "
              "{\"title\":str,\"title_options\":[3],\"hook\":str,\"sections\":[{\"heading\":str,\"narration\":str,"
              "\"visual_prompt\":str,\"broll_keywords\":[2 concrete nouns],\"seconds\":number}],\"description\":str,"
              "\"tags\":[8],\"hashtags\":[3],\"cta\":str,\"thumbnail_text\":str,\"thumbnail_prompt\":str}.")
    for attempt in range(3):
        try:
            d = _extract_json(provider.complete(sysb, prompt, want_json=True, max_tokens=2500, temperature=0.9))
            if isinstance(d, dict) and d.get("sections"):
                for s in d["sections"]:
                    s.setdefault("broll_keywords", [])
                    s["seconds"] = float(s.get("seconds") or _seconds(s.get("narration", "")))
                d["model_used"] = getattr(provider, "name", "llm")
                return d
        except Exception:
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def _llm_long_chunked(provider, topic, niche, persona, insight_txt, emit=None) -> dict | None:
    """Build a full ~10-min script in small calls so the response never truncates:
    one compact PLAN call (headings + beats + metadata), then narration written in
    safe batches of 3 sections."""
    sysb = (f"You are an elite faceless-YouTube documentary scriptwriter for the niche '{niche}'. Narrator persona: "
            f"{persona}. {_compact_rules('long')} Output ONLY valid JSON, no markdown." + insight_txt)
    n = int(settings.get("long_sections", 12))
    tgt = int(settings.get("long_target_minutes", 10))
    plan_prompt = (
        f"Plan a ~{tgt}-minute long-form video about: \"{topic}\". Return STRICT JSON {{\"title\":str,"
        f"\"title_options\":[5 strings],\"hook\":str,\"description\":str,\"tags\":[12 strings],\"hashtags\":[4 strings],"
        f"\"cta\":str,\"thumbnail_text\":str,\"thumbnail_prompt\":str,\"sections\":[{{\"heading\":str,\"beat\":str,"
        f"\"visual_prompt\":str,\"broll_keywords\":[3 strings]}}]}}. Provide EXACTLY {n} sections covering DISTINCT "
        f"consequences/angles, ordered for retention with the biggest payoff after section {max(8, n-3)}. "
        f"'beat' = ONE short sentence on what the section covers. 'hook' = the spoken 0-3s cold open.")
    plan = None
    for attempt in range(3):
        try:
            plan = _extract_json(provider.complete(sysb, plan_prompt, want_json=True, max_tokens=3500, temperature=0.85))
            if isinstance(plan, dict) and plan.get("sections"):
                break
        except Exception:
            plan = None
        time.sleep(1.5 * (attempt + 1))
    if not isinstance(plan, dict):
        return None
    sections = plan.get("sections") or []
    if len(sections) < 6:
        return None
    title = plan.get("title") or topic
    if emit:
        emit(level="info", stage="script", message=f"planned {len(sections)} sections; writing narration…")

    built: list[dict] = []
    for i in range(0, len(sections), 3):
        batch = sections[i:i + 3]
        labels = " | ".join(f"({j+1}) {s.get('heading','')}: {s.get('beat','')}" for j, s in enumerate(batch))
        np = (f"For the video \"{title}\", write the spoken NARRATION for these {len(batch)} sections IN ORDER: {labels}. "
              f"Each narration MUST be 140-180 words of vivid spoken documentary prose, advancing a NEW consequence with "
              f"but/therefore momentum and keeping an open loop. Return STRICT JSON {{\"narrations\":[string, ...]}} with "
              f"one entry per section in the SAME order.")
        narrs = None
        try:
            d = _extract_json(provider.complete(sysb, np, want_json=True, max_tokens=3500, temperature=0.92))
            if isinstance(d, dict):
                narrs = d.get("narrations")
        except Exception:
            narrs = None
        for k, sec in enumerate(batch):
            text = narrs[k] if isinstance(narrs, list) and k < len(narrs) and isinstance(narrs[k], str) else ""
            sec["narration"] = text
            sec.setdefault("broll_keywords", [])
            sec.setdefault("visual_prompt", sec.get("heading", title))
            sec["seconds"] = _seconds(text) if text else 0.0
            sec.pop("beat", None)
            built.append(sec)
        if emit:
            wc = sum(len((s.get("narration") or "").split()) for s in built)
            emit(level="info", stage="script", message=f"narration {min(i+3,len(sections))}/{len(sections)} sections · {wc} words")

    built = [s for s in built if s.get("narration") and len(s["narration"].split()) >= 30]
    if len(built) < 6:
        return None
    return {
        "title": title,
        "title_options": plan.get("title_options") or [title],
        "hook": plan.get("hook") or built[0]["narration"][:220],
        "sections": built,
        "description": plan.get("description") or "",
        "tags": plan.get("tags") or [],
        "hashtags": plan.get("hashtags") or [],
        "cta": plan.get("cta") or "",
        "thumbnail_text": plan.get("thumbnail_text") or "WHAT IF?",
        "thumbnail_prompt": plan.get("thumbnail_prompt") or f"{topic}, dramatic cinematic, ultra high contrast, no text",
        "model_used": getattr(provider, "name", "llm") + "+chunked",
    }


def _llm_script(topic: str, fmt: str, channel, insights: list[Insight], emit=None) -> dict | None:
    provider = _real_llm()
    if not provider:
        return None
    niche = channel.niche if channel else "What If"
    persona = (channel.persona or "calm, suspenseful documentary narrator") if channel else "documentary narrator"
    insight_txt = ""
    if insights:
        insight_txt = " APPLY THESE LESSONS: " + "; ".join((i.recommendation or i.statement) for i in insights[:8])
    if fmt == "short":
        return _llm_short(provider, topic, niche, persona, insight_txt)
    return _llm_long_chunked(provider, topic, niche, persona, insight_txt, emit=emit)


def _word_count(sections: list[dict]) -> int:
    return sum(len((s.get("narration") or "").split()) for s in sections)


def _expand_sections(provider, topic: str, existing_headings: list, n_more: int) -> list[dict]:
    """Ask the LLM for N more non-repeating deep-dive sections to extend runtime."""
    sysp = "You write long-form YouTube documentary narration. Output ONLY valid JSON."
    prompt = (f"For the video \"{topic}\", write {n_more} ADDITIONAL sections that continue the deep dive and do NOT "
              f"repeat these existing headings: {existing_headings}. Each section's narration MUST be 130-180 words of "
              f"fully-written spoken prose, advancing a NEW consequence/angle/twist with but/therefore momentum and "
              f"keeping an open loop. Return STRICT JSON: {{\"sections\":[{{\"heading\":str,\"narration\":str,"
              f"\"visual_prompt\":str,\"broll_keywords\":[str],\"seconds\":number}}]}}.")
    try:
        raw = provider.complete(sysp, prompt, want_json=True, max_tokens=6000, temperature=0.92)
        data = _extract_json(raw)
        secs = data.get("sections", []) if isinstance(data, dict) else []
        out = []
        for s in secs:
            if not s.get("narration"):
                continue
            s.setdefault("broll_keywords", [])
            s.setdefault("visual_prompt", s.get("heading", topic))
            s["seconds"] = float(s.get("seconds") or _seconds(s.get("narration", "")))
            out.append(s)
        return out
    except Exception:
        return []


# ── stage ────────────────────────────────────────────────────────────────
class ScriptStage(Stage):
    name = "script"
    weight = 1.2

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._build, ctx)

    def _resolve_topic(self, ctx: PipelineContext) -> str:
        if ctx.video.topic:
            return ctx.video.topic
        if ctx.video.title:
            return ctx.video.title
        # auto-pick a topic for autopilot videos
        try:
            from . import research
            ids = research.generate_topics(ctx.channel.id if ctx.channel else None, n=1)
            if ids:
                with session_scope() as s:
                    from ..models import ResearchTopic
                    t = s.get(ResearchTopic, ids[0])
                    if t:
                        t.status = "used"
                        s.add(t)
                        topic = t.title
                        ctx.emit(level="info", stage=self.name, message=f"auto-picked topic: {topic}")
                        with session_scope() as s2:
                            v = s2.get(Video, ctx.video.id)
                            v.research_topic_id = ids[0]
                            s2.add(v)
                        return topic
        except Exception as e:  # noqa: BLE001
            ctx.emit(level="warn", stage=self.name, message=f"auto-topic failed ({e}); using a default")
        import random
        seed = (playbook.niche_top_pick().get("example_titles") or ["What If the Internet Disappeared for a Year?"])
        return seed[(ctx.video.id or 0) % len(seed)]

    def _build(self, ctx: PipelineContext) -> None:
        fmt = "short" if ctx.video.fmt == "short" else "long"

        # Pre-written (e.g. Claude-authored) script attached → use it directly,
        # skip the runtime LLM entirely (highest quality, fully deterministic).
        pre = (ctx.video.meta or {}).get("script_json")
        prewritten = isinstance(pre, dict) and bool(pre.get("sections"))

        # Kids-song channels run a completely different writer: a singable lyric
        # song + an animation scene-plan (not documentary narration). Handled
        # fully here, then SongStage turns the lyrics into the audio track.
        if not prewritten and ctx.channel and getattr(ctx.channel, "kind", "") == "kids_song":
            self._build_kids(ctx, fmt)
            return

        # AI/tech NEWS channels: ground the script in REAL, current news.
        if not prewritten and ctx.channel and getattr(ctx.channel, "kind", "") == "news":
            self._build_news(ctx, fmt)
            return

        if prewritten:
            topic = ctx.video.topic or pre.get("title", "")
            insights = []
            data = pre
            _pwc = sum(len((x.get("narration") or "").split()) for x in pre["sections"])
            ctx.emit(level="success", stage=self.name,
                     message=f"Using pre-written script ({len(pre['sections'])} sections · {_pwc} words "
                             f"· ~{_pwc/_WPM:.1f} min)")
        else:
            topic = self._resolve_topic(ctx)
            insights = _active_insights(ctx.channel.id if ctx.channel else None)
            ctx.emit(level="info", stage=self.name,
                     message=f"Drafting {fmt} script for: {topic}"
                             + (f" (applying {len(insights)} insight(s))" if insights else ""))
            data = _llm_script(topic, fmt, ctx.channel, insights, emit=ctx.emit)
            if data:
                ctx.emit(level="info", stage=self.name, message=f"LLM draft via {data.get('model_used')}")
            else:
                ctx.emit(level="info", stage=self.name,
                         message="No real LLM available — using the playbook procedural writer (free).")
                data = _template_script(topic, fmt, ctx.channel)

        # normalise list-valued fields — a real LLM may emit null for optional keys,
        # which would otherwise crash slicing/iteration or persist None into JSON columns.
        for _k in ("tags", "title_options", "hashtags"):
            if not isinstance(data.get(_k), list):
                data[_k] = []
        for _sec in data.get("sections", []):
            if not isinstance(_sec.get("broll_keywords"), list):
                _sec["broll_keywords"] = []

        sections = data["sections"]

        # Enforce long-form length (YouTube favours 8-12 min for mid-rolls). If a
        # real LLM was used but came back short, expand with more sections until
        # we reach the target runtime. (Skip for curated pre-written scripts.)
        if fmt == "long" and not prewritten:
            provider = _real_llm()
            target_words = int(settings.get("long_target_minutes", 10)) * _WPM
            min_words = int(settings.get("long_min_minutes", 8)) * _WPM
            wc = _word_count(sections)
            attempts = 0
            while provider and wc < target_words and attempts < 4 and len(sections) < 20:
                more = _expand_sections(provider, topic, [s.get("heading") for s in sections], 4)
                if not more:
                    break
                sections.extend(more)
                wc = _word_count(sections)
                attempts += 1
                ctx.emit(level="info", stage=self.name,
                         message=f"extending for length → {wc} words (~{wc/_WPM:.1f} min, {len(sections)} sections)")
            data["sections"] = sections
            if wc < min_words:
                ctx.emit(level="warn", stage=self.name,
                         message=f"script ~{wc/_WPM:.1f} min — under the {min_words//_WPM} min target "
                                 f"(connect a stronger LLM in Settings for longer scripts)")

        full_narration = "\n\n".join(s.get("narration", "") for s in sections)
        word_count = len(full_narration.split())
        est_seconds = sum(float(s.get("seconds", 0) or 0) for s in sections)

        # ── SEO: channel-specific tags + research-backed description (chapters
        #    are estimated here from section lengths; the Voice stage refines them
        #    with real timestamps). ──
        merged_tags = seo.merge_tags(ctx.channel, data.get("tags"))
        chapters = seo.build_chapters(sections)
        seo_description = seo.build_description(ctx.channel, data, chapters_text=chapters, tags=merged_tags)
        hashtags = seo.channel_seo(ctx.channel)["hashtags"] or data.get("hashtags", [])

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            v.title = data.get("title") or topic
            v.topic = topic
            v.hook = data.get("hook", "")
            v.description = seo_description
            v.tags = merged_tags
            v.style = (ctx.channel.visual_style if ctx.channel else "")
            v.status = VideoStatus.SCRIPTED
            meta = dict(v.meta or {})
            meta["thumbnail_text"] = data.get("thumbnail_text", "WHAT IF?")
            meta["thumbnail_prompt"] = data.get("thumbnail_prompt", "")
            meta["est_seconds"] = round(est_seconds, 1)
            meta["risk"] = safety.assess(full_narration)   # demonetization risk check
            v.insights_used = [i.id for i in insights]
            v.meta = meta
            s.add(v)
            sc = Script(video_id=v.id, title_options=data.get("title_options", []),
                        hook=data.get("hook", ""), sections=sections, full_narration=full_narration,
                        description=seo_description, tags=merged_tags,
                        hashtags=hashtags, cta=data.get("cta", ""),
                        word_count=word_count, model_used=data.get("model_used", "template"))
            s.add(sc)

        ctx.data["script"] = data
        ctx.emit(level="success", stage=self.name,
                 message=f"Script ready: {len(sections)} sections · {word_count} words · ~{est_seconds/60:.1f} min",
                 data={"title": data.get("title"), "sections": len(sections), "words": word_count})

    # ── kids-song writer ─────────────────────────────────────────────────
    def _build_kids(self, ctx: PipelineContext, fmt: str) -> None:
        """Write a kid-safe sing-along song + animation scene-plan (ages 2-6).

        Uses the smart LLM with the children's-songwriter prompt; falls back to a
        deterministic singable template so a kids video is produced with ZERO keys.
        Stores the lyrics (Script.full_narration + meta['lyrics']) and the per-scene
        animation prompts; SongStage then composes the actual audio track."""
        topic = ctx.video.topic or ctx.video.title
        if not topic:
            kid_defaults = ["The Colors of the Rainbow", "Counting to Ten", "Animals on the Farm",
                            "The Shapes Song", "Days of the Week", "Please and Thank You",
                            "Twinkle Little Raindrop", "The Bedtime Moon"]
            topic = kid_defaults[(ctx.video.id or 0) % len(kid_defaults)]

        chan_settings = (ctx.channel.settings if ctx.channel else None) or {}
        style_name = chan_settings.get("kids_style") or settings.get("kids_style", "nursery")
        n_scenes = int(chan_settings.get("kids_scenes") or settings.get("kids_scenes", 8))

        ctx.emit(level="info", stage=self.name, message=f"Writing a kids song for: {topic}")

        # Priority order for the song's words (best first):
        #   1) Claude-authored lyrics injected via meta['song_plan'] — the smart
        #      model hand-writes a far better, safer, catchier song than any free
        #      runtime LLM, and it's used VERBATIM.
        #   2) the configured runtime LLM (Groq/Gemini/…) with the kids prompt.
        #   3) a deterministic singable template (works with zero keys).
        pre_plan = (ctx.video.meta or {}).get("song_plan")
        plan = None
        if isinstance(pre_plan, dict) and (pre_plan.get("scenes") or pre_plan.get("lyrics")):
            plan = pre_plan
            model_used = "claude-authored"
            ctx.emit(level="success", stage=self.name,
                     message="Using Claude-authored lyrics (premium hand-written song, used verbatim).")
        else:
            provider = _real_llm()
            if provider:
                try:
                    raw = provider.complete(
                        lyrics.song_system(),
                        lyrics.song_prompt(topic, channel=ctx.channel, n_scenes=n_scenes, style=style_name),
                        want_json=True, max_tokens=3000, temperature=0.9)
                    plan = _extract_json(raw)
                except Exception:  # noqa: BLE001
                    plan = None
            if isinstance(plan, dict) and (plan.get("scenes") or plan.get("lyrics")):
                model_used = getattr(provider, "name", "llm") + "+kids"
                ctx.emit(level="info", stage=self.name, message=f"kids song drafted via {model_used}")
            else:
                plan = lyrics.template_song(topic, channel=ctx.channel, n_scenes=n_scenes, style=style_name)
                model_used = "template-kids"
                ctx.emit(level="info", stage=self.name,
                         message="No LLM available — using the deterministic kids-song template (free).")

        sections = lyrics.to_sections(plan, ctx.channel)
        full = lyrics.full_lyrics(plan)
        title = plan.get("title") or topic
        tags = seo.merge_tags(ctx.channel, plan.get("tags") or [])
        hashtags = plan.get("hashtags") or ["#kids", "#nurseryrhymes", "#kidssong"]
        base_desc = (plan.get("description") or f"Sing along to {title}! A fun, gentle song for little ones.").strip()
        description = f"{base_desc}\n\nLyrics:\n{full}\n\n{' '.join(hashtags)}"

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            v.title = title
            v.topic = topic
            v.hook = sections[0]["narration"] if sections else ""
            v.description = description
            v.tags = tags
            v.style = (ctx.channel.visual_style if ctx.channel else "bright 2D cartoon")
            v.status = VideoStatus.SCRIPTED
            meta = dict(v.meta or {})
            meta["is_song"] = True
            meta["song_style"] = plan.get("style") or ""
            meta["lyrics"] = full
            meta["thumbnail_text"] = plan.get("thumbnail_text") or title.upper()[:20]
            meta["thumbnail_prompt"] = (plan.get("thumbnail_prompt")
                                        or f"{title}, bright wholesome 2D cartoon, pastel colors, no text")
            meta["est_seconds"] = sum(float(x.get("seconds", 0) or 0) for x in sections)
            meta["risk"] = safety.assess(full)
            v.meta = meta
            s.add(v)
            s.add(Script(video_id=v.id, title_options=[title], hook=meta["thumbnail_text"],
                         sections=sections, full_narration=full, description=description, tags=tags,
                         hashtags=hashtags, cta=plan.get("theme", ""), word_count=len(full.split()),
                         model_used=model_used))

        ctx.data["script"] = {"title": title, "sections": sections,
                              "style": plan.get("style"), "is_song": True}
        ctx.emit(level="success", stage=self.name,
                 message=f"Kids song scripted: {len(sections)} scenes · {len(full.split())} words of lyrics "
                         f"· style '{style_name}'.",
                 data={"title": title, "scenes": len(sections)})

    # ── live AI-news writer ──────────────────────────────────────────────
    def _build_news(self, ctx: PipelineContext, fmt: str) -> None:
        """Fetch REAL current AI news, then write an accurate roundup grounded in it
        (no hallucinated stories). Each section carries the real source/url/og-image
        so the Assets stage can show the actual article visuals, and the description
        lists every source link for credibility + SEO."""
        n = int(settings.get("news_stories", 6))
        hours = int(settings.get("news_hours", 96))
        ctx.emit(level="info", stage=self.name, message=f"Fetching live AI news (last {hours}h)…")
        stories = news.top_stories(n=n + 12, hours=hours)
        stories = self._curate_news(stories, n)
        ctx.emit(level=("success" if stories else "warn"), stage=self.name,
                 message=(f"Pulled {len(stories)} top stories: "
                          + "; ".join(s.get("title", "")[:40] for s in stories[:3]) + "…")
                 if stories else "No live news fetched (network?) — using a general AI explainer.")

        data = None
        provider = _real_llm()
        if stories and provider:
            data = self._news_llm(provider, stories, fmt, ctx)
        if not data and stories:
            data = self._news_template(stories, ctx)     # accurate fallback straight from headlines
        if not data:
            # ultimate fallback: a generic AI explainer so the channel still produces.
            data = _llm_script("The biggest recent breakthroughs in artificial intelligence", fmt,
                               ctx.channel, [], emit=ctx.emit) or _template_script(
                "The biggest recent breakthroughs in artificial intelligence", fmt, ctx.channel)

        for _k in ("tags", "title_options", "hashtags"):
            if not isinstance(data.get(_k), list):
                data[_k] = []
        sections = data["sections"]
        # Cold-open HOOK spoken first (retention), if the writer produced one.
        hook_text = (data.get("hook") or "").strip()
        if hook_text and (not sections or sections[0].get("heading") != "Intro"):
            sections.insert(0, {
                "heading": "Intro", "narration": hook_text,
                "shots": ["fast AI-news intro montage: multiple tech company logos (OpenAI, Google, Nvidia), "
                          "a futuristic news studio, bold neon headlines"],
                "broll_keywords": ["AI"], "entity": "", "seconds": _seconds(hook_text)})
        # Every AI-news video closes with a spoken + on-screen CTA (subscribe + comment).
        cta_line = (data.get("cta") or "").strip()
        if "subscrib" not in cta_line.lower() or "comment" not in cta_line.lower():
            cta_line = ("Thanks for watching! Subscribe for more AI news every day, and comment what you "
                        "want to see next.")
        sections.append({
            "heading": "Subscribe", "narration": cta_line,
            "shots": ["a glowing red YouTube subscribe button and a notification bell with comment speech "
                      "bubbles, sleek dark channel outro card"],
            "broll_keywords": ["subscribe"], "entity": "", "seconds": _seconds(cta_line),
        })
        data["cta"] = cta_line
        full_narration = "\n\n".join(s.get("narration", "") for s in sections)

        # description: the LLM blurb + a real "Stories & sources" link list (credibility + SEO)
        srcs = "\n".join(f"• {s.get('title','')} — {s.get('url','')}" for s in stories) if stories else ""
        merged_tags = seo.merge_tags(ctx.channel, data.get("tags"))
        hashtags = data.get("hashtags") or ["#AI", "#ainews", "#technology", "#tech"]
        description = (data.get("description") or "Your AI news roundup.").strip()
        if srcs:
            description += "\n\n📰 Stories & sources:\n" + srcs
        description += "\n\n" + " ".join(hashtags)
        attrib = ((ctx.channel.settings or {}).get("music_attribution") if ctx.channel else "")
        if attrib:
            description += "\n\n" + attrib

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            v.title = data.get("title") or "AI News Roundup"
            v.topic = "AI news roundup"
            v.hook = data.get("hook", "")
            v.description = description
            v.tags = merged_tags
            v.style = (ctx.channel.visual_style if ctx.channel else "")
            v.status = VideoStatus.SCRIPTED
            meta = dict(v.meta or {})
            meta["is_news"] = True
            meta["thumbnail_text"] = data.get("thumbnail_text", "AI NEWS")
            meta["thumbnail_prompt"] = data.get("thumbnail_prompt", "")
            meta["sources"] = [{"title": s.get("title"), "url": s.get("url"),
                                "source": s.get("source")} for s in stories]
            meta["est_seconds"] = sum(float(x.get("seconds", 0) or 0) for x in sections)
            meta["risk"] = safety.assess(full_narration)
            v.meta = meta
            s.add(v)
            s.add(Script(video_id=v.id, title_options=data.get("title_options", []),
                         hook=data.get("hook", ""), sections=sections, full_narration=full_narration,
                         description=description, tags=merged_tags, hashtags=hashtags,
                         cta=data.get("cta", ""), word_count=len(full_narration.split()),
                         model_used=data.get("model_used", "news")))

        ctx.data["script"] = {"title": data.get("title"), "sections": sections, "is_news": True}
        ctx.emit(level="success", stage=self.name,
                 message=f"AI-news script ready: {len(sections)} stories · {len(full_narration.split())} words "
                         f"· grounded in {len(stories)} live sources.",
                 data={"title": data.get("title"), "stories": len(sections)})

    def _curate_news(self, stories: list[dict], n: int) -> list[dict]:
        """Keep only genuinely AI-relevant stories, drop noise/PR/dev-posts/off-topic,
        and de-duplicate near-identical stories — so the roundup is clean + on-topic."""
        block = ("show hn", "ask hn", "new glenn", "rocket", "spacex", "blue origin", " cfd",
                 "archetype", "horoscope", "coupon", "discount code", "sponsored", "async rust")

        def ai_relevant(low: str) -> bool:
            if re.search(r"\b(a\.?i|ml|llm|gpt|gpu|agi)\b", low):
                return True
            return any(t in low for t in (
                "artificial intelligence", "machine learning", "openai", "anthropic", "claude",
                "gemini", "chatgpt", "deepmind", "neural", "chatbot", "copilot", "llama", "mistral",
                "grok", "generative", "nvidia", "language model", "ai model", "agent", "robot",
                "transformer", "inference", "hugging face", "perplexity", "midjourney", "sora"))

        out: list[dict] = []
        seen: list[tuple[str, set]] = []
        for s in stories:
            title = (s.get("title") or "").strip()
            low = (title + " " + (s.get("summary") or "")).lower()
            if not title or any(b in low for b in block) or not ai_relevant(low):
                continue
            toks = set(re.findall(r"[a-z0-9]+", title.lower()))
            ent = (s.get("entity") or "").lower()
            if any(((ent and ent == e2 and len(toks & t2) / max(1, min(len(toks), len(t2))) > 0.3)
                    or len(toks & t2) / max(1, min(len(toks), len(t2))) > 0.5) for e2, t2 in seen):
                continue
            seen.append((ent, toks))
            out.append(s)
            if len(out) >= n:
                break
        return out or stories[:n]

    def _news_llm(self, provider, stories: list[dict], fmt: str, ctx: PipelineContext) -> dict | None:
        """Retention-engineered, GROUNDED news writer. Two-phase (like the long-form
        documentary writer) so the script reliably hits length AND depth:
          1) a PLAN call orders the real stories for retention (biggest last) and
             writes a cold-open hook + per-story angle + literal shot list;
          2) NARRATION is written in batches of 3, grounded in the real summaries,
             each ending with a tease into the next story."""
        long = fmt == "long"
        tgt = int(settings.get("long_target_minutes", 10)) if long else 1
        digest = news.news_digest(stories)
        sysb = ("You are an elite faceless AI/tech-news YouTube host: sharp, fast, energetic and lightly "
                "opinionated, writing for MAXIMUM RETENTION. You NEVER invent facts. Output ONLY valid JSON.")

        # ── 1) PLAN ──────────────────────────────────────────────────────
        plan_prompt = (
            f"Plan a ~{tgt}-minute AI-news roundup using ONLY these REAL stories (use every one; order them "
            f"for retention — strong opener, build momentum, hold the biggest/most surprising story for LAST "
            f"as the payoff):\n\nSTORIES:\n{digest}\n\nReturn STRICT JSON {{\"title\":str (punchy, names the "
            f"biggest story, <=70 chars; never just 'AI News'), \"hook\":str (a 40-60 word cold-open that "
            f"teases 2-3 of the wildest stories and PROMISES the biggest is coming — a real curiosity gap), "
            f"\"sections\":[{{\"heading\":str (story headline), \"angle\":str (one sentence: the spin / why it "
            f"matters), \"shots\":[3 literal image beats that name real things], \"story_index\":int (1-based "
            f"from the list)}}], \"cta\":str, \"tags\":[12], \"hashtags\":[4], \"thumbnail_text\":str (<=4 words "
            f"UPPERCASE), \"thumbnail_prompt\":str, \"description\":str}}. Provide ALL {len(stories)} stories.")
        plan = None
        for attempt in range(3):
            try:
                plan = _extract_json(provider.complete(sysb, plan_prompt, want_json=True,
                                                       max_tokens=2600, temperature=0.85))
                if isinstance(plan, dict) and plan.get("sections"):
                    break
            except Exception:
                plan = None
            time.sleep(1.2 * (attempt + 1))
        if not isinstance(plan, dict) or not plan.get("sections"):
            return None
        psecs = plan["sections"]
        title = plan.get("title") or "AI News"
        words_each = "170-210" if long else "70-110"

        # ── 2) NARRATION in batches of 3 (grounded + with transitions) ───
        built: list[dict] = []
        for b in range(0, len(psecs), 4):
            batch = psecs[b:b + 4]
            lab = []
            for j, ps in enumerate(batch):
                idx = int(ps.get("story_index", 0) or 0) - 1
                facts = stories[idx].get("summary", "") if 0 <= idx < len(stories) else ""
                lab.append(f"({j + 1}) HEADLINE: {ps.get('heading', '')} | ANGLE: {ps.get('angle', '')} | "
                           f"FACTS: {facts[:280]}")
            np_ = (f"For the AI-news video \"{title}\", write the spoken NARRATION for these {len(batch)} "
                   f"stories IN ORDER. Each = {words_each} words: open with a punchy line, deliver the key "
                   f"FACTS (accurate to the FACTS given — never invent), say why it matters, give a sharp "
                   f"quick take, and end with a one-line TEASE into the next story. Conversational broadcast "
                   f"energy, but/therefore momentum, zero filler.\n\nSTORIES:\n" + "\n".join(lab)
                   + "\n\nReturn STRICT JSON {\"narrations\":[string, ...]} in the SAME order.")
            narrs = None
            for attempt in range(3):
                try:
                    d = _extract_json(provider.complete(sysb, np_, want_json=True,
                                                        max_tokens=3000, temperature=0.9))
                    if isinstance(d, dict) and isinstance(d.get("narrations"), list):
                        narrs = d["narrations"]
                        break
                except Exception:
                    pass
                time.sleep(1.0 * (attempt + 1))
            for j, ps in enumerate(batch):
                text = (narrs[j] if isinstance(narrs, list) and j < len(narrs)
                        and isinstance(narrs[j], str) else "") or f"{ps.get('heading', '')}. {ps.get('angle', '')}"
                sec = {"heading": ps.get("heading", "AI update"), "narration": text,
                       "shots": [s for s in (ps.get("shots") or []) if str(s).strip()],
                       "broll_keywords": [], "seconds": _seconds(text)}
                idx = int(ps.get("story_index", 0) or 0) - 1
                if 0 <= idx < len(stories):
                    st = stories[idx]
                    sec["news_url"] = st.get("url")
                    sec["news_urls"] = st.get("urls") or ([st.get("url")] if st.get("url") else [])
                    sec["news_source"] = st.get("source") or (st.get("sources") or [""])[0]
                    sec["news_image"] = st.get("image")
                    sec["entity"] = st.get("entity")
                    sec["broll_keywords"] = [st.get("entity", "AI")]
                if not sec["shots"]:
                    ent = sec.get("entity", "AI")
                    sec["shots"] = [f"{ent} logo and headquarters",
                                    f"{ent} product on screens inside a data center",
                                    "futuristic AI neural network with glowing chips"]
                built.append(sec)
            wc = sum(len((s.get("narration") or "").split()) for s in built)
            ctx.emit(level="info", stage=self.name,
                     message=f"narration {min(b + 4, len(psecs))}/{len(psecs)} stories · {wc} words "
                             f"(~{wc / _WPM:.1f} min)")
        if not built:
            return None
        return {
            "title": title, "title_options": [title], "hook": plan.get("hook", ""),
            "sections": built, "description": plan.get("description", ""),
            "tags": plan.get("tags", []), "hashtags": plan.get("hashtags", []),
            "cta": plan.get("cta", ""), "thumbnail_text": plan.get("thumbnail_text", "AI NEWS"),
            "thumbnail_prompt": plan.get("thumbnail_prompt", ""),
            "model_used": getattr(provider, "name", "llm") + "+news-chunked",
        }

    def _news_template(self, stories: list[dict], ctx: PipelineContext) -> dict:
        vstyle = (ctx.channel.visual_style if ctx.channel else "sleek futuristic tech")
        sections = []
        for st in stories:
            narration = f"{st.get('title','')}. {st.get('summary','')}".strip()
            sections.append({
                "heading": st.get("title", "AI update"),
                "narration": narration,
                "visual_prompt": f"{st.get('entity','AI')} artificial intelligence, {vstyle}",
                "broll_keywords": [st.get("entity", "AI")],
                "shots": [f"{st.get('entity','AI')} brand logo and headquarters building",
                          f"{st.get('entity','AI')} technology on screens inside a data center with servers",
                          "futuristic AI neural network with glowing data and chips"],
                "seconds": _seconds(narration),
                "news_url": st.get("url"),
                "news_urls": st.get("urls") or ([st.get("url")] if st.get("url") else []),
                "news_source": st.get("source"),
                "news_image": st.get("image"), "entity": st.get("entity"),
            })
        top = stories[0].get("title", "The Latest in AI")
        return {
            "title": f"AI News: {top[:55]}",
            "title_options": [f"AI News: {top[:55]}"],
            "hook": top,
            "sections": sections,
            "description": "Your roundup of the biggest AI news right now.",
            "tags": ["ai news", "artificial intelligence", "tech news", "openai", "ai", "technology"],
            "hashtags": ["#AI", "#ainews", "#technology", "#tech"],
            "cta": "Subscribe for daily AI news!",
            "thumbnail_text": "AI NEWS",
            "thumbnail_prompt": f"artificial intelligence news, {vstyle}, high contrast, futuristic, no text",
            "model_used": "news-template",
        }
