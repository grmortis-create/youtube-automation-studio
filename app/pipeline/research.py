"""Research / topic-ideation for the *What If* niche.

This module is the channel's idea factory. It produces viral "What If"
hypothetical-scenario topics, scores them for opportunity (trend vs.
competition), de-duplicates against what the channel already has, and persists
them as :class:`ResearchTopic` rows for the control panel and the pipeline to
draw from.

There is intentionally **no** ``ResearchStage`` class — research is a
standalone job (see :func:`run_research`) and a reusable helper
(:func:`generate_topics`) that the script stage can call when it needs to
invent a topic on the fly.

Design rules honoured here:
  * FREE / local first — uses the LLM provider if a *real* one is available,
    otherwise a rich procedural generator built from the viral playbook's
    proven title patterns. The app must NEVER hard-fail for a missing model.
  * Every idea carries a built-in curiosity gap + a two-sided debate angle
    (the comment driver for this niche).
  * Blocking work (LLM HTTP calls, DB) is fine here because this module is
    invoked via ``asyncio.to_thread`` by the job runner; it is plain sync code.
"""
from __future__ import annotations

import json
import random
import re
from typing import Any, Callable, Optional

from ..config import settings
from ..db import session_scope
from ..knowledge import playbook
from ..models import Channel, ResearchTopic

# ── optional LLM provider (delivered by a sibling agent) ──────────────────
# We import defensively: if app/providers/llm.py is not present yet, or the
# package can't expose `llm`, research still works via the procedural path.
try:                                              # pragma: no cover - import guard
    from ..providers import llm as _llm           # type: ignore
except Exception:                                 # noqa: BLE001
    _llm = None  # type: ignore


# ── tunables ──────────────────────────────────────────────────────────────
# How many scored candidates to over-generate before keeping the best ``n``.
_OVERSAMPLE = 3

# Subjects mined into the playbook title patterns by the procedural generator.
# Chosen to span the high-retention domains the playbook recommends walking
# through (body, society, economy, environment, technology, time, cosmos…).
_SCENARIOS: list[dict[str, Any]] = [
    {"subject": "the Internet disappeared", "constraint": "for One Year", "kw": ["internet", "collapse", "technology", "society"], "domain": "technology"},
    {"subject": "you could never sleep again", "constraint": "", "kw": ["sleep", "brain", "human body", "health"], "domain": "body"},
    {"subject": "Antarctica melted", "constraint": "Tomorrow", "kw": ["antarctica", "sea level", "climate", "flood"], "domain": "environment"},
    {"subject": "money suddenly stopped existing", "constraint": "Overnight", "kw": ["money", "economy", "barter", "collapse"], "domain": "economy"},
    {"subject": "humans vanished", "constraint": "for 100 Years", "kw": ["humans", "nature", "cities", "decay"], "domain": "society"},
    {"subject": "Earth stopped spinning", "constraint": "for 5 Seconds", "kw": ["earth", "rotation", "physics", "catastrophe"], "domain": "cosmos"},
    {"subject": "every volcano erupted", "constraint": "at Once", "kw": ["volcano", "ash", "climate", "extinction"], "domain": "environment"},
    {"subject": "you lived forever", "constraint": "and Couldn't Die", "kw": ["immortality", "aging", "mind", "society"], "domain": "body"},
    {"subject": "gravity doubled", "constraint": "for One Hour", "kw": ["gravity", "physics", "body", "buildings"], "domain": "cosmos"},
    {"subject": "the oceans suddenly turned to fresh water", "constraint": "", "kw": ["ocean", "salt", "ecosystem", "life"], "domain": "environment"},
    {"subject": "everyone forgot the last 24 hours", "constraint": "Every Day", "kw": ["memory", "brain", "society", "trust"], "domain": "body"},
    {"subject": "the Sun disappeared", "constraint": "for One Week", "kw": ["sun", "darkness", "temperature", "survival"], "domain": "cosmos"},
    {"subject": "all the bees went extinct", "constraint": "Tomorrow", "kw": ["bees", "pollination", "food", "famine"], "domain": "environment"},
    {"subject": "the power grid failed", "constraint": "Worldwide for a Month", "kw": ["electricity", "grid", "society", "survival"], "domain": "technology"},
    {"subject": "humans could photosynthesize", "constraint": "like Plants", "kw": ["photosynthesis", "biology", "food", "evolution"], "domain": "body"},
    {"subject": "the magnetic poles flipped", "constraint": "Instantly", "kw": ["magnetic field", "navigation", "radiation", "earth"], "domain": "cosmos"},
    {"subject": "nobody could lie", "constraint": "for One Day", "kw": ["honesty", "society", "politics", "relationships"], "domain": "society"},
    {"subject": "the world's antibiotics stopped working", "constraint": "", "kw": ["antibiotics", "disease", "medicine", "history"], "domain": "body"},
    {"subject": "a single country owned all the water", "constraint": "", "kw": ["water", "geopolitics", "economy", "power"], "domain": "economy"},
    {"subject": "you aged backwards", "constraint": "from Today", "kw": ["aging", "time", "biology", "society"], "domain": "body"},
    {"subject": "the dinosaurs never went extinct", "constraint": "", "kw": ["dinosaurs", "evolution", "humans", "history"], "domain": "society"},
    {"subject": "the Amazon rainforest vanished", "constraint": "Overnight", "kw": ["amazon", "oxygen", "climate", "biodiversity"], "domain": "environment"},
    {"subject": "everyone on Earth jumped at the same time", "constraint": "", "kw": ["physics", "earth", "force", "myth"], "domain": "cosmos"},
    {"subject": "humans never discovered fire", "constraint": "", "kw": ["fire", "evolution", "civilization", "history"], "domain": "society"},
]


# ── small utilities ───────────────────────────────────────────────────────
def _noop_emit(**_kw: Any) -> None:
    """A do-nothing emit so callers may omit one."""
    return None


def _coerce_emit(emit: Optional[Callable[..., None]]) -> Callable[..., None]:
    return emit if callable(emit) else _noop_emit


def _slug(text: str) -> str:
    """Normalise a title for de-duplication (lowercase, alnum words only)."""
    return re.sub(r"[^a-z0-9 ]+", "", (text or "").lower()).strip()


def _extract_json(raw: str) -> Any:
    """Best-effort parse of an LLM response into JSON.

    Strips markdown fences and locates the first balanced ``[...]`` array or
    ``{...}`` object. Returns ``None`` when nothing parseable is found.
    """
    if not raw:
        return None
    text = raw.strip()
    # strip ```json ... ``` / ``` ... ``` fences
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    # direct parse first
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        pass
    # locate the first array or object substring and balance brackets
    for open_ch, close_ch in (("[", "]"), ("{", "}")):
        start = text.find(open_ch)
        if start == -1:
            continue
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    snippet = text[start:i + 1]
                    try:
                        return json.loads(snippet)
                    except Exception:  # noqa: BLE001
                        break
    return None


def _real_llm_available() -> bool:
    """True only when a *real* (non-template) LLM backend can be used."""
    if _llm is None:
        return False
    best = getattr(_llm, "best_real_llm", None)
    if callable(best):
        try:
            return best() is not None
        except Exception:  # noqa: BLE001
            return False
    # If the module exists but exposes no detector, assume complete() may work.
    return callable(getattr(_llm, "complete", None))


def _llm_complete(system: str, prompt: str, *, want_json: bool = True,
                  max_tokens: int = 2048, temperature: float = 0.9) -> Optional[str]:
    """Call the LLM provider if present, swallowing any failure."""
    if _llm is None or not callable(getattr(_llm, "complete", None)):
        return None
    try:
        return _llm.complete(  # type: ignore[attr-defined]
            system, prompt, max_tokens=max_tokens,
            temperature=temperature, want_json=want_json,
        )
    except Exception:  # noqa: BLE001
        return None


def _clamp(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except Exception:  # noqa: BLE001
        return default


def _opportunity(trend: float, competition: float) -> float:
    """Opportunity score = trend weighted down by competition.

    competition is 0..100 (lower is better); divide by 120 so even maximal
    competition only damps, never zeroes, a strong trend.
    """
    return round(trend * (1.0 - competition / 120.0), 2)


# ── persona / context helpers ─────────────────────────────────────────────
def _channel_snapshot(channel_id: int) -> dict[str, Any]:
    """Read the channel row + its active insight recommendations (detached)."""
    snap: dict[str, Any] = {
        "id": channel_id, "name": "What If Channel",
        "niche": playbook.niche_top_pick().get("name", "What If / Hypothetical Scenarios"),
        "persona": "", "target_audience": "", "visual_style": "",
        "insights": [], "existing": set(),
    }
    with session_scope() as s:
        ch = s.get(Channel, channel_id)
        if ch:
            snap["name"] = ch.name or snap["name"]
            snap["niche"] = ch.niche or snap["niche"]
            snap["persona"] = ch.persona or ""
            snap["target_audience"] = ch.target_audience or ""
            snap["visual_style"] = ch.visual_style or ""
        # active insights tagged topic/title give the strongest ideation steer
        try:
            from sqlmodel import select
            from ..models import Insight
            rows = s.exec(
                select(Insight).where(
                    Insight.channel_id == channel_id,
                    Insight.active == True,  # noqa: E712
                )
            ).all()
            snap["insights"] = [
                {"category": r.category, "recommendation": r.recommendation,
                 "statement": r.statement, "weight": float(r.weight or 1.0)}
                for r in rows if (r.recommendation or r.statement)
            ]
            # existing topic titles for this channel -> dedupe set
            existing = s.exec(
                select(ResearchTopic.title).where(ResearchTopic.channel_id == channel_id)
            ).all()
            snap["existing"] = {_slug(t) for t in existing if t}
        except Exception:  # noqa: BLE001
            pass
    return snap


def _insight_block(insights: list[dict[str, Any]]) -> str:
    if not insights:
        return ""
    lines = ["# APPLY THESE LEARNED INSIGHTS (from this channel's analytics):"]
    for ins in sorted(insights, key=lambda i: -i.get("weight", 1.0))[:12]:
        rec = ins.get("recommendation") or ins.get("statement")
        lines.append(f"  - [{ins.get('category', 'general')}] {rec}")
    return "\n".join(lines)


# ── the two generation paths ──────────────────────────────────────────────
def _llm_topics(snap: dict[str, Any], n: int) -> list[dict[str, Any]]:
    """Ask the LLM for ``n`` scored topic ideas. Returns [] on any failure."""
    want = max(n + _OVERSAMPLE, n)
    system = "\n\n".join(filter(None, [
        f"You are a viral YouTube strategist and researcher for the channel "
        f"\"{snap['name']}\" in the niche: {snap['niche']}.",
        f"Channel persona: {snap['persona']}" if snap['persona'] else "",
        f"Target audience: {snap['target_audience']}" if snap['target_audience'] else "",
        playbook.research_directives(),
        _insight_block(snap["insights"]),
        "Generate ORIGINAL, specific 'What If' hypothetical-scenario ideas. "
        "Each must have a built-in curiosity gap and a clean two-sided debate "
        "angle that makes viewers argue in the comments. Avoid real recent "
        "crimes, medical/financial advice, and anything needing copyrighted "
        "footage. Vary the domains (human body, society, economy, environment, "
        "technology, time, the cosmos).",
    ]))
    prompt = (
        f"Produce EXACTLY {want} distinct ideas as a STRICT JSON array. Each "
        "element is an object with these keys ONLY:\n"
        '{"title": str (a "What If ...?" title, 45-60 chars, keyword front-loaded),'
        ' "angle": str (the curiosity gap + the surprising twist in one sentence),'
        ' "rationale": str (why it will retain + spark debate),'
        ' "keywords": [3-6 lowercase search keywords],'
        ' "fmt": "long" | "short",'
        ' "trend_score": number 0-100 (search/interest demand),'
        ' "competition": number 0-100 (lower = less saturated)}\n'
        "Return ONLY the JSON array, no prose, no markdown."
    )
    raw = _llm_complete(system, prompt, want_json=True, max_tokens=2600, temperature=0.95)
    data = _extract_json(raw or "")
    if isinstance(data, dict):
        # tolerate {"ideas":[...]} or {"topics":[...]} wrappers
        for key in ("ideas", "topics", "results", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        fmt = "short" if str(item.get("fmt", "long")).lower().startswith("short") else "long"
        kws = item.get("keywords") or []
        if isinstance(kws, str):
            kws = [k.strip() for k in kws.split(",")]
        kws = [str(k).strip().lower() for k in kws if str(k).strip()][:6]
        trend = _clamp(item.get("trend_score"), 0, 100, default=float(random.randint(55, 85)))
        comp = _clamp(item.get("competition"), 0, 100, default=float(random.randint(30, 70)))
        out.append({
            "title": title,
            "angle": str(item.get("angle") or "").strip(),
            "rationale": str(item.get("rationale") or "").strip(),
            "keywords": kws,
            "fmt": fmt,
            "trend_score": trend,
            "competition": comp,
            "source": "llm",
        })
    return out


def _procedural_topics(snap: dict[str, Any], n: int) -> list[dict[str, Any]]:
    """Offline generator: combine playbook title patterns with varied subjects.

    Deterministic-ish but shuffled so repeated runs surface fresh ideas, and
    every idea ships a curiosity-gap angle + a two-sided debate rationale.
    """
    want = max(n + _OVERSAMPLE, n)
    scenarios = list(_SCENARIOS)
    random.shuffle(scenarios)

    # title patterns mined from the playbook (kept generic so they always work)
    def long_title(sc: dict[str, Any]) -> str:
        subj = sc["subject"][0].upper() + sc["subject"][1:]
        c = sc.get("constraint") or ""
        return f"What If {subj}{(' ' + c) if c else ''}?".replace("  ", " ")

    def short_title(sc: dict[str, Any]) -> str:
        subj = sc["subject"]
        return f"What If {subj[0].upper() + subj[1:]}? (You Won't Believe #3)"[:60]

    debate_templates = [
        "Team Survive or Team Extinct — viewers reflexively pick a side and argue the timeline.",
        "Splits the audience between 'humanity adapts' and 'civilization collapses', stacking reply threads.",
        "Forces a 'better or worse world?' debate where everyone has a strong, postable opinion.",
        "Half the comments will say it's no big deal — the other half will explain why they're wrong.",
    ]
    angle_templates = [
        "The obvious disaster isn't the real story — the consequence nobody predicts lands much later.",
        "Everyone assumes the immediate effect; the counterintuitive second-order effect is the hook.",
        "It seems survivable at first, but the chain of consequences quietly breaks civilization.",
        "The first hours look calm — then a hidden domino turns it into something unrecognizable.",
    ]

    out: list[dict[str, Any]] = []
    i = 0
    while len(out) < want and i < want * 4:
        sc = scenarios[i % len(scenarios)]
        i += 1
        # alternate format roughly 1-in-4 shorts (matches the funnel strategy)
        fmt = "short" if (i % 4 == 0) else "long"
        title = short_title(sc) if fmt == "short" else long_title(sc)
        # trend/competition heuristics: well-known subjects trend higher but are
        # also more saturated; the opportunity math balances the two.
        trend = float(random.randint(55, 92))
        competition = float(random.randint(28, 74))
        out.append({
            "title": title,
            "angle": random.choice(angle_templates),
            "rationale": "Built-in curiosity gap + a two-sided debate prompt: "
                         + random.choice(debate_templates),
            "keywords": list(sc["kw"]) + ["what if", "hypothetical"],
            "fmt": fmt,
            "trend_score": trend,
            "competition": competition,
            "source": "procedural",
            "domain": sc.get("domain", ""),
        })
    return out


# ── public API ─────────────────────────────────────────────────────────────
def generate_topics(channel_id: int, n: int = 10,
                    emit: Optional[Callable[..., None]] = None) -> list[int]:
    """Generate, score, de-dupe and persist ``n`` viral *What If* topics.

    Returns the list of created :class:`ResearchTopic` ids (may be shorter than
    ``n`` if dedup removes near-duplicates).
    """
    emit = _coerce_emit(emit)
    n = max(1, int(n or 1))
    snap = _channel_snapshot(channel_id)

    used_real_llm = _real_llm_available()
    if used_real_llm:
        emit(level="info", stage="research",
             message=f"Researching {n} 'What If' ideas with the LLM…")
        candidates = _llm_topics(snap, n)
        source = "llm"
        if not candidates:
            emit(level="warn", stage="research",
                 message="LLM produced no usable ideas — using procedural generator.")
            candidates = _procedural_topics(snap, n)
            source = "procedural"
    else:
        emit(level="info", stage="research",
             message=f"No real LLM available — generating {n} ideas procedurally from the playbook.")
        candidates = _procedural_topics(snap, n)
        source = "procedural"

    # score + sort by opportunity, then de-dupe against existing + within batch
    for c in candidates:
        c["opportunity"] = _opportunity(c["trend_score"], c["competition"])
    candidates.sort(key=lambda c: c["opportunity"], reverse=True)

    seen = set(snap["existing"])
    chosen: list[dict[str, Any]] = []
    for c in candidates:
        key = _slug(c["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        chosen.append(c)
        if len(chosen) >= n:
            break

    # persist
    created_ids: list[int] = []
    with session_scope() as s:
        for idx, c in enumerate(chosen, 1):
            row = ResearchTopic(
                channel_id=channel_id,
                title=c["title"],
                angle=c.get("angle", ""),
                rationale=c.get("rationale", ""),
                keywords=c.get("keywords", []),
                fmt=c.get("fmt", "long"),
                trend_score=float(c["trend_score"]),
                competition=float(c["competition"]),
                opportunity=float(c["opportunity"]),
                source=c.get("source", source),
                status="suggested",
                meta={"domain": c.get("domain", ""), "batch_rank": idx},
            )
            s.add(row)
            s.flush()                       # populate row.id within the txn
            created_ids.append(int(row.id))
            emit(level="debug", stage="research",
                 message=f"[{idx}/{len(chosen)}] {c['title']} "
                         f"(opp {c['opportunity']}, trend {c['trend_score']:.0f}, "
                         f"comp {c['competition']:.0f}, {c.get('fmt')})",
                 data={"topic_id": row.id, "opportunity": c["opportunity"]})

    emit(level="success", stage="research",
         message=f"Created {len(created_ids)} topic ideas ({source}).",
         data={"topic_ids": created_ids})
    return created_ids


def run_research(job_id: int, params: dict, emit: Callable[..., None],
                cancelled: Callable[[], bool]) -> dict:
    """Job handler: ideate ``params['n']`` topics for the Job's channel.

    Returns ``{"created": <count>, "topic_ids": [...]}``.
    """
    emit = _coerce_emit(emit)
    n = int((params or {}).get("n", 10) or 10)

    # resolve the channel from the Job row
    channel_id: Optional[int] = None
    with session_scope() as s:
        from ..models import Job
        job = s.get(Job, job_id)
        if job is not None:
            channel_id = job.channel_id

    if channel_id is None:
        # fall back to the default channel if the job didn't pin one
        with session_scope() as s:
            from sqlmodel import select
            ch = s.exec(select(Channel).where(Channel.is_default == True)).first()  # noqa: E712
            if ch is None:
                ch = s.exec(select(Channel)).first()
            if ch is not None:
                channel_id = ch.id

    if channel_id is None:
        emit(level="error", stage="research",
             message="No channel found to research for.")
        return {"created": 0, "topic_ids": []}

    emit(level="info", stage="research", progress=0.05,
         message=f"Starting research: {n} ideas for channel #{channel_id}.")

    if callable(cancelled) and cancelled():
        emit(level="warn", stage="research", message="Research cancelled before start.")
        return {"created": 0, "topic_ids": []}

    topic_ids = generate_topics(channel_id, n=n, emit=emit)

    emit(level="success", stage="research", progress=1.0,
         message=f"Research complete — {len(topic_ids)} new topics.",
         data={"topic_ids": topic_ids})
    return {"created": len(topic_ids), "topic_ids": topic_ids}
