"""The learning loop — closes the feedback cycle.

`run_learn` analyses published-video performance against the viral playbook's
numeric targets and writes machine- AND human-readable :class:`Insight` rows.
The script-writing stage reads the active insights next time it produces a
video, so every lesson learned here steers the *next* batch of content.

Design notes
------------
* We never hard-fail: missing analytics, a missing LLM, a malformed snapshot —
  all degrade gracefully with a warning emit and a best-effort fallback.
* When there is NOT yet enough analytics data we still seed the writer with the
  playbook's current best-practice insights (``evidence={"source":"playbook"}``,
  confidence ~0.6) so video #1 already benefits from researched guidance.
* Insights are *upserted*: an insight is keyed by (channel_id, category,
  recommendation-fingerprint). Re-running learn refreshes statement/confidence
  on an existing row instead of piling up duplicates, and supersedes (marks
  ``active=False``) any older active insight in the same category+scope that the
  current pass did not re-emit.
* Categories are weighted by ``playbook.algorithm_weights()`` mapped onto the
  insight category taxonomy, so high-signal lessons (retention, comments,
  session) carry more ``weight`` and the writer can prioritise them.
"""
from __future__ import annotations

import hashlib
import json
import statistics
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from sqlmodel import select

from ..db import session_scope
from ..knowledge import playbook
from ..models import (
    AnalyticsSnapshot,
    Channel,
    Insight,
    Video,
    VideoStatus,
)
from ..providers.base import ensure_loaded, pick


# ── category taxonomy & weight mapping ────────────────────────────────────
# Insight.category vocabulary (mirrors the model docstring):
#   hook | title | topic | length | thumbnail | timing | pacing | cta | general
_CATEGORIES = ["hook", "title", "topic", "length", "thumbnail", "timing", "pacing", "cta", "general"]

# Map the playbook's algorithm-signal phrases onto our category taxonomy so a
# category inherits the importance of the algorithm signals it influences. The
# playbook signal strings are long sentences, so we match on stable keywords.
_SIGNAL_KEYWORDS = {
    "length": ("average view duration", "% viewed", "audience retention", "session watch"),
    "pacing": ("average view duration", "audience retention", "satisfaction"),
    "hook": ("velocity in first hour", "audience retention", "swipe-away"),
    "title": ("click-through rate", "thumbnail+title"),
    "thumbnail": ("click-through rate", "thumbnail+title"),
    "timing": ("velocity in first hour", "first 24-48h"),
    "cta": ("comments / shares / likes", "subscribers gained"),
    "topic": ("returning viewers", "satisfaction"),
    "general": ("satisfaction",),
}

# Sensible default if the playbook cannot be parsed.
_DEFAULT_WEIGHT = 0.5


def _category_weights() -> dict[str, float]:
    """Return a normalised 0..1 weight per insight category derived from the
    playbook's algorithm-signal weights. Higher == apply more strongly."""
    try:
        signals = playbook.algorithm_weights()  # {signal_phrase[:60]: weight}
    except Exception:
        signals = {}
    # lower-cased signal text -> weight for keyword matching
    sig_items = [(s.lower(), float(w)) for s, w in (signals or {}).items()]
    out: dict[str, float] = {}
    for cat, keywords in _SIGNAL_KEYWORDS.items():
        matched = [w for text, w in sig_items if any(k in text for k in keywords)]
        out[cat] = max(matched) if matched else _DEFAULT_WEIGHT
    # normalise to 0..1 against the strongest matched signal
    top = max(out.values()) if out else 1.0
    if top <= 0:
        top = 1.0
    return {c: round(w / top, 3) for c, w in out.items()}


# ── small helpers ─────────────────────────────────────────────────────────
def _safe_div(num: float, den: float, default: float = 0.0) -> float:
    return float(num) / float(den) if den else default


def _fingerprint(channel_id: Optional[int], category: str, recommendation: str) -> str:
    """Stable identity for an insight so re-runs upsert instead of duplicating.
    We key on the *recommendation gist* (first 80 chars, normalised) rather than
    the statement, because the statement carries volatile numbers."""
    gist = (recommendation or "").strip().lower()[:80]
    raw = f"{channel_id or 0}|{category}|{gist}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _publish_hour(v: Video) -> Optional[int]:
    dt = v.published_at or v.scheduled_at
    if isinstance(dt, datetime):
        return dt.hour
    return None


def _hook_formula(v: Video) -> Optional[str]:
    meta = v.meta or {}
    for k in ("hook_formula", "hook_name", "hook_pattern"):
        if meta.get(k):
            return str(meta[k])
    return None


def _title_pattern(v: Video) -> Optional[str]:
    meta = v.meta or {}
    for k in ("title_pattern", "title_formula"):
        if meta.get(k):
            return str(meta[k])
    return None


def _thumb_text_len(v: Video) -> Optional[int]:
    txt = (v.meta or {}).get("thumbnail_text")
    if isinstance(txt, str) and txt.strip():
        return len(txt.split())
    return None


# ── feature/outcome extraction ────────────────────────────────────────────
def _video_record(v: Video, snap: Optional[AnalyticsSnapshot]) -> dict[str, Any]:
    """Flatten one video + its latest analytics snapshot into a feature row."""
    views = float(snap.views) if snap else 0.0
    rec: dict[str, Any] = {
        "video_id": v.id,
        "title": v.title,
        "fmt": v.fmt or "long",
        "duration_min": round((v.duration_sec or 0.0) / 60.0, 2),
        "publish_hour": _publish_hour(v),
        "hook_formula": _hook_formula(v),
        "title_pattern": _title_pattern(v),
        "thumb_words": _thumb_text_len(v),
        # outcomes (normalised per-view where it makes sense)
        "views": views,
        "avp": float(snap.avg_view_percentage) if snap else 0.0,
        "watch_min": float(snap.watch_time_minutes) if snap else 0.0,
        "ctr": float(snap.ctr) if snap else 0.0,
        "comments_per_view": _safe_div(snap.comments, views) if snap else 0.0,
        "likes_per_view": _safe_div(snap.likes, views) if snap else 0.0,
        "shares_per_view": _safe_div(snap.shares, views) if snap else 0.0,
        "subs_per_view": _safe_div(snap.subscribers_gained, views) if snap else 0.0,
        "has_data": snap is not None and views > 0,
    }
    return rec


def _latest_snapshot(session, video_id: int) -> Optional[AnalyticsSnapshot]:
    rows = session.exec(
        select(AnalyticsSnapshot)
        .where(AnalyticsSnapshot.video_id == video_id)
        .order_by(AnalyticsSnapshot.ts.desc())
    ).all()
    return rows[0] if rows else None


# ── derived, evidence-backed insights ─────────────────────────────────────
def _derive_insights(records: list[dict[str, Any]], targets: dict[str, Any],
                     cat_w: dict[str, float]) -> list[dict[str, Any]]:
    """Compare features to outcomes and the playbook targets. Returns a list of
    insight dicts {category, statement, recommendation, confidence, evidence,
    weight}. Only emits a lesson when there is enough signal to back it."""
    out: list[dict[str, Any]] = []
    data = [r for r in records if r["has_data"]]
    if not data:
        return out

    longs = [r for r in data if r["fmt"] == "long"]
    n = len(data)

    def add(category: str, statement: str, recommendation: str,
            confidence: float, evidence: dict[str, Any]) -> None:
        out.append({
            "category": category,
            "statement": statement,
            "recommendation": recommendation,
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
            "evidence": evidence,
            "weight": cat_w.get(category, _DEFAULT_WEIGHT),
        })

    # ---- LENGTH: does duration correlate with retention? -----------------
    if len(longs) >= 4:
        median_len = statistics.median(r["duration_min"] for r in longs)
        short_grp = [r for r in longs if r["duration_min"] <= median_len]
        long_grp = [r for r in longs if r["duration_min"] > median_len]
        if short_grp and long_grp:
            avp_short = statistics.mean(r["avp"] for r in short_grp)
            avp_long = statistics.mean(r["avp"] for r in long_grp)
            if abs(avp_long - avp_short) >= 3.0:  # meaningful gap
                better = "longer" if avp_long > avp_short else "shorter"
                hi = max(avp_long, avp_short)
                lo = min(avp_long, avp_short)
                lift = round(hi - lo, 1)
                len_hi = (statistics.mean(r["duration_min"] for r in long_grp)
                          if better == "longer"
                          else statistics.mean(r["duration_min"] for r in short_grp))
                add(
                    "length",
                    f"{better.capitalize()} long-form videos retain {lift} pts better "
                    f"({round(hi,1)}% vs {round(lo,1)}% avg-view-%) across {len(longs)} videos.",
                    f"Target ~{round(len_hi)} min for long-form (the {better} cohort wins); "
                    f"trim/expand the script to land there. Playbook target {targets.get('long_form_minutes')} min.",
                    confidence=min(0.85, 0.5 + 0.04 * len(longs)),
                    evidence={"source": "analytics", "n": len(longs),
                              "avp_short": round(avp_short, 1), "avp_long": round(avp_long, 1),
                              "median_min": round(median_len, 1)},
                )

    # ---- TIMING: which publish hour earns the best retention? ------------
    by_hour: dict[int, list[float]] = {}
    for r in data:
        if r["publish_hour"] is not None:
            by_hour.setdefault(r["publish_hour"], []).append(r["avp"])
    hours_with_enough = {h: v for h, v in by_hour.items() if len(v) >= 2}
    if len(hours_with_enough) >= 2:
        best_h = max(hours_with_enough, key=lambda h: statistics.mean(hours_with_enough[h]))
        worst_h = min(hours_with_enough, key=lambda h: statistics.mean(hours_with_enough[h]))
        best_avp = statistics.mean(hours_with_enough[best_h])
        worst_avp = statistics.mean(hours_with_enough[worst_h])
        if best_h != worst_h and (best_avp - worst_avp) >= 4.0:
            add(
                "timing",
                f"Videos published around {best_h:02d}:00 retain {round(best_avp-worst_avp,1)} pts "
                f"better than {worst_h:02d}:00 ({round(best_avp,1)}% vs {round(worst_avp,1)}%).",
                f"Schedule uploads near {best_h:02d}:00 local to hit the audience's peak-online "
                f"hour and maximise first-hour velocity.",
                confidence=0.6,
                evidence={"source": "analytics", "best_hour": best_h, "worst_hour": worst_h,
                          "samples": {str(h): len(v) for h, v in hours_with_enough.items()}},
            )

    # ---- HOOK formula performance ----------------------------------------
    by_hook: dict[str, list[float]] = {}
    for r in data:
        if r["hook_formula"]:
            by_hook.setdefault(r["hook_formula"], []).append(r["avp"])
    hooks_enough = {h: v for h, v in by_hook.items() if len(v) >= 2}
    if len(hooks_enough) >= 2:
        best_hook = max(hooks_enough, key=lambda h: statistics.mean(hooks_enough[h]))
        best_val = statistics.mean(hooks_enough[best_hook])
        overall = statistics.mean(r["avp"] for r in data)
        if best_val - overall >= 3.0:
            add(
                "hook",
                f"The '{best_hook}' hook holds {round(best_val,1)}% avg-view-% "
                f"vs the {round(overall,1)}% channel average.",
                f"Default to the '{best_hook}' cold-open formula; A/B weaker hooks against it.",
                confidence=0.65,
                evidence={"source": "analytics", "best_hook": best_hook,
                          "samples": {h: len(v) for h, v in hooks_enough.items()}},
            )

    # ---- TITLE pattern click-through -------------------------------------
    by_title: dict[str, list[float]] = {}
    for r in data:
        if r["title_pattern"] and r["ctr"] > 0:
            by_title.setdefault(r["title_pattern"], []).append(r["ctr"])
    titles_enough = {t: v for t, v in by_title.items() if len(v) >= 2}
    if len(titles_enough) >= 2:
        best_title = max(titles_enough, key=lambda t: statistics.mean(titles_enough[t]))
        best_ctr = statistics.mean(titles_enough[best_title])
        avg_ctr = statistics.mean(r["ctr"] for r in data if r["ctr"] > 0)
        if best_ctr - avg_ctr >= 0.5:
            add(
                "title",
                f"Title pattern '{best_title}' earns {round(best_ctr,2)}% CTR "
                f"vs {round(avg_ctr,2)}% average.",
                f"Favour the '{best_title}' title structure; front-load the keyword in the first 45 chars.",
                confidence=0.6,
                evidence={"source": "analytics", "best_pattern": best_title,
                          "avg_ctr": round(avg_ctr, 2)},
            )

    # ---- THUMBNAIL text length -------------------------------------------
    by_words: dict[int, list[float]] = {}
    for r in data:
        if r["thumb_words"] is not None and r["ctr"] > 0:
            by_words.setdefault(r["thumb_words"], []).append(r["ctr"])
    words_enough = {w: v for w, v in by_words.items() if len(v) >= 2}
    if len(words_enough) >= 2:
        best_w = max(words_enough, key=lambda w: statistics.mean(words_enough[w]))
        best_ctr = statistics.mean(words_enough[best_w])
        add(
            "thumbnail",
            f"Thumbnails with {best_w} word(s) of text average {round(best_ctr,2)}% CTR — the best tested.",
            f"Keep thumbnail text at ~{best_w} word(s) (playbook max 3); add NEW info not in the title.",
            confidence=0.55,
            evidence={"source": "analytics", "best_word_count": best_w},
        )

    # ---- CTA / engagement: comments & shares vs playbook target ----------
    target_cpm = float(targets.get("comments_per_1k_views_good", 5.0)) / 1000.0
    avg_cpv = statistics.mean(r["comments_per_view"] for r in data)
    if avg_cpv < target_cpm and n >= 3:
        add(
            "cta",
            f"Comments-per-view ({avg_cpv*1000:.1f}/1k) is below the {target_cpm*1000:.0f}/1k playbook target.",
            "Close every long-form with a sharp two-sided debate prompt at the value peak; "
            "pin a question comment on publish and reply fast to compound comment velocity.",
            confidence=0.7,
            evidence={"source": "analytics", "avg_comments_per_1k": round(avg_cpv * 1000, 2),
                      "target_per_1k": round(target_cpm * 1000, 1)},
        )

    # ---- RETENTION / pacing vs AVP target --------------------------------
    if longs:
        avg_avp_long = statistics.mean(r["avp"] for r in longs)
        target_avp = float(targets.get("long_avg_view_percentage", 50.0))
        if avg_avp_long < target_avp:
            add(
                "pacing",
                f"Long-form avg-view-% is {round(avg_avp_long,1)}%, under the {target_avp:.0f}% target.",
                "Tighten the first 30s (cold-open the payoff, kill preamble), add a pattern interrupt "
                "every 30-40s, and run silence-removal — retention is the heaviest ranking signal.",
                confidence=0.75,
                evidence={"source": "analytics", "avg_avp": round(avg_avp_long, 1),
                          "target": target_avp, "n": len(longs)},
            )

    return out


# ── LLM narrative synthesis (optional) ────────────────────────────────────
def _llm_summarise(records: list[dict[str, Any]], targets: dict[str, Any],
                   cat_w: dict[str, float], emit: Callable) -> list[dict[str, Any]]:
    """If a real LLM is available, ask it to summarise the data into a few
    high-confidence narrative insights as STRICT JSON. Best-effort: any failure
    returns an empty list and emits a warning."""
    try:
        ensure_loaded()
        provider = pick("llm", None)
    except Exception:
        provider = None
    if provider is None or getattr(provider, "name", "template") == "template":
        return []

    data = [r for r in records if r["has_data"]]
    if len(data) < 3:
        return []

    # Compact the data so we don't blow the context window.
    compact = [{
        "fmt": r["fmt"], "min": r["duration_min"], "hour": r["publish_hour"],
        "hook": r["hook_formula"], "avp": round(r["avp"], 1), "ctr": round(r["ctr"], 2),
        "cmt_per_1k": round(r["comments_per_view"] * 1000, 2),
        "shares_per_1k": round(r["shares_per_view"] * 1000, 2),
        "subs_per_1k": round(r["subs_per_view"] * 1000, 2),
    } for r in data[:40]]

    system = (
        "You are a YouTube growth analyst. Given per-video features and outcomes, "
        "find the few strongest, ACTIONABLE patterns a scriptwriter can apply next time. "
        "Be concrete and numeric. Reply with STRICT JSON only: a list of objects "
        '{"category","statement","recommendation","confidence"} where category is one of '
        f"{_CATEGORIES}, confidence is 0..1. No prose, no markdown fences."
    )
    prompt = (
        "Playbook targets: " + json.dumps(targets) + "\n\n"
        "Per-video data (one object per published video):\n" + json.dumps(compact) +
        "\n\nReturn 2-5 high-confidence insights as a JSON list."
    )

    try:
        raw = provider.complete(system, prompt, max_tokens=1024,
                                temperature=0.4, want_json=True)
    except Exception as e:  # noqa: BLE001
        emit(level="warn", stage="learn", message=f"LLM summarise skipped: {e}")
        return []

    parsed = _parse_json_list(raw)
    out: list[dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category", "general")).strip().lower()
        if cat not in _CATEGORIES:
            cat = "general"
        stmt = str(item.get("statement", "")).strip()
        rec = str(item.get("recommendation", "")).strip()
        if not stmt or not rec:
            continue
        try:
            conf = float(item.get("confidence", 0.6))
        except (TypeError, ValueError):
            conf = 0.6
        out.append({
            "category": cat,
            "statement": stmt,
            "recommendation": rec,
            "confidence": round(max(0.0, min(1.0, conf)), 2),
            "evidence": {"source": "llm", "model": getattr(provider, "name", "llm")},
            "weight": cat_w.get(cat, _DEFAULT_WEIGHT),
        })
    if out:
        emit(level="info", stage="learn",
             message=f"LLM distilled {len(out)} narrative insight(s)")
    return out


def _parse_json_list(raw: str) -> list:
    """Tolerant JSON-list extractor (handles stray prose / code fences)."""
    if not raw:
        return []
    txt = raw.strip()
    if txt.startswith("```"):
        # strip ```json ... ``` fences
        txt = txt.strip("`")
        nl = txt.find("\n")
        if nl != -1:
            txt = txt[nl + 1:]
    try:
        val = json.loads(txt)
        if isinstance(val, list):
            return val
        if isinstance(val, dict):
            return [val]
    except Exception:
        pass
    # fall back to slicing the outermost [...]
    start, end = txt.find("["), txt.rfind("]")
    if start != -1 and end > start:
        try:
            val = json.loads(txt[start:end + 1])
            if isinstance(val, list):
                return val
        except Exception:
            pass
    return []


# ── playbook-seeded insights (cold start) ─────────────────────────────────
def _seed_insights(cat_w: dict[str, float]) -> list[dict[str, Any]]:
    """Current best-practice insights drawn straight from the playbook so the
    writer has guidance from video #1. Marked source=playbook, confidence ~0.6."""
    pb = playbook.get_playbook()
    targets = playbook.target_metrics()
    seeds: list[dict[str, Any]] = []

    def add(category: str, statement: str, recommendation: str, conf: float = 0.6) -> None:
        seeds.append({
            "category": category,
            "statement": statement,
            "recommendation": recommendation,
            "confidence": conf,
            "evidence": {"source": "playbook"},
            "weight": cat_w.get(category, _DEFAULT_WEIGHT),
        })

    add("hook",
        "The premise IS the hook in this niche; videos that land the full hook by 2.5-3s "
        "with a proof image hold the highest first-30s retention.",
        "Cold-open with the What-If scenario stated plainly + an AI proof image within 2s; "
        "cut ALL preamble; tease the biggest consequence without resolving it.")
    add("length",
        f"Long-form retains best at {targets.get('long_form_minutes')} minutes with the biggest "
        "payoff held until after minute 8, enabling 2-3 mid-rolls.",
        f"Write long-form to {targets.get('long_form_minutes')} min; reserve the single most "
        "shocking consequence for after minute 8.")
    add("pacing",
        f"Target ~{targets.get('target_wpm')} WPM with a pattern interrupt every 30-40s and a "
        "visual change every 15-25s sustains attention.",
        f"Narrate at ~{targets.get('target_wpm')} WPM; slow to 130-150 on the key reveal; keep "
        "at least one open loop live at all times; max 0.5s dead air.")
    add("title",
        "Front-loaded-keyword 'What If [Scenario]?' titles in 45-60 chars carry the highest CTR "
        "without clickbait.",
        "Use the 'What If [Specific Scenario]?' pattern; put the keyword in the first ~45 chars; "
        "never duplicate the thumbnail text.")
    add("thumbnail",
        "Single high-contrast focal subject + 0-3 words of NEW text (not in the title) maximises CTR.",
        "One dominant subject filling 40-60% of frame, 30%+ contrast vs background, 0-3 outlined "
        "words adding curiosity (e.g. 'GONE', 'WHY?').")
    add("cta",
        "Comments and shares outweigh likes in 2026; one specific two-sided debate prompt drives them.",
        "Close with a 'Team A vs Team B' debate prompt on the scenario's outcome; ask for ONE "
        "primary action; pin a question comment on publish.")
    add("timing",
        "First-hour velocity is a strong seed signal; publishing at the audience peak-online hour "
        "concentrates early engagement.",
        "Publish at the channel's peak-online hour and notify the warm list in the first minutes.")
    add("topic",
        "A recurring 'What If' series with auto-added playlists drives returning viewers and "
        "session watch time — the heaviest 2025-2026 signal.",
        "Build every video as part of a themed series; end on an open loop to the next episode and "
        "point the end screen at the series playlist.")
    return seeds


# ── upsert / supersede ────────────────────────────────────────────────────
def _persist(channel_id: Optional[int], insights: list[dict[str, Any]],
             seeded: bool) -> int:
    """Upsert insight rows for one channel scope and supersede stale ones.

    Returns the number of insights written/refreshed. Identity = fingerprint of
    (channel_id, category, recommendation gist). Rows in the same scope that were
    active but NOT re-emitted this pass are marked inactive (superseded)."""
    written = 0
    seen_fps: set[str] = set()
    with session_scope() as s:
        # existing active insights in this scope, keyed by fingerprint
        existing = s.exec(
            select(Insight).where(Insight.channel_id == channel_id)
        ).all()
        by_fp: dict[str, Insight] = {}
        for row in existing:
            fp = _fingerprint(row.channel_id, row.category, row.recommendation)
            # keep the most recent if collisions
            prev = by_fp.get(fp)
            if prev is None or (row.created_at or datetime.min) >= (prev.created_at or datetime.min):
                by_fp[fp] = row

        for ins in insights:
            fp = _fingerprint(channel_id, ins["category"], ins["recommendation"])
            seen_fps.add(fp)
            row = by_fp.get(fp)
            if row is None:
                row = Insight(
                    channel_id=channel_id,
                    category=ins["category"],
                    statement=ins["statement"],
                    recommendation=ins["recommendation"],
                    evidence=ins["evidence"],
                    confidence=float(ins["confidence"]),
                    weight=float(ins.get("weight", _DEFAULT_WEIGHT)),
                    active=True,
                )
                s.add(row)
            else:
                # refresh in place (numbers/confidence/evidence may have moved)
                row.statement = ins["statement"]
                row.recommendation = ins["recommendation"]
                row.evidence = ins["evidence"]
                row.confidence = float(ins["confidence"])
                row.weight = float(ins.get("weight", _DEFAULT_WEIGHT))
                row.active = True
                s.add(row)
            written += 1

        # supersede active insights we did NOT re-emit this pass — but never let
        # fresh analytics-derived insights wipe out the playbook seeds if this
        # run was itself a seed-only run (we only prune within the same source
        # class to avoid thrashing the cold-start guidance).
        for fp, row in by_fp.items():
            if fp in seen_fps or not row.active:
                continue
            row_source = (row.evidence or {}).get("source")
            if seeded and row_source != "playbook":
                # a seed pass should not deactivate real analytics insights
                continue
            if (not seeded) and row_source == "playbook":
                # a real-data pass supersedes the cold-start seeds for that scope
                row.active = False
                s.add(row)
            elif row_source != "playbook":
                row.active = False
                s.add(row)
    return written


# ── public entry point ─────────────────────────────────────────────────────
def run_learn(job_id: int, params: dict, emit: Callable, cancelled: Callable) -> dict:
    """Analyse performance and write Insight rows that steer the next videos.

    params: {"channel_id": int|None}. With None we learn across every channel
    (per-channel scope plus a global pass for channel-agnostic lessons).
    """
    emit(level="info", stage="learn", message="Starting learning pass", progress=0.02)

    targets = playbook.target_metrics()
    cat_w = _category_weights()

    # resolve channel scope(s)
    requested = params.get("channel_id")
    with session_scope() as s:
        if requested is not None:
            ch_ids: list[Optional[int]] = [int(requested)]
        else:
            ch_ids = [c.id for c in s.exec(select(Channel)).all()]
            ch_ids.append(None)  # also a global / channel-agnostic scope
        if not ch_ids:
            ch_ids = [None]

    total_written = 0
    any_data = False
    seeded_any = False
    per_channel: dict[str, int] = {}
    scopes = [c for c in ch_ids if c is not None] + ([None] if None in ch_ids else [])
    n_scopes = max(1, len(scopes))

    for idx, ch_id in enumerate(scopes):
        if cancelled():
            emit(level="warn", stage="learn", message="Cancelled")
            break

        # gather published videos + latest snapshot for this scope
        records: list[dict[str, Any]] = []
        with session_scope() as s:
            q = select(Video).where(Video.status == VideoStatus.PUBLISHED)
            if ch_id is not None:
                q = q.where(Video.channel_id == ch_id)
            vids = s.exec(q).all()
            for v in vids:
                snap = _latest_snapshot(s, v.id)
                records.append(_video_record(v, snap))

        scope_label = f"channel {ch_id}" if ch_id is not None else "all channels"
        has_data = any(r["has_data"] for r in records)

        if has_data:
            any_data = True
            derived = _derive_insights(records, targets, cat_w)
            narrative = _llm_summarise(records, targets, cat_w, emit)
            insights = derived + narrative
            # If, despite having videos, nothing derivable surfaced, fall back to seeds
            seeded = False
            if not insights:
                insights = _seed_insights(cat_w)
                seeded = True
                seeded_any = True
            written = _persist(ch_id, insights, seeded=seeded)
            emit(level="success", stage="learn",
                 message=f"{scope_label}: {written} insight(s) from "
                         f"{sum(1 for r in records if r['has_data'])} videos"
                         + (" (seeded fallback)" if seeded else ""),
                 data={"derived": len(derived), "narrative": len(narrative)})
        else:
            # cold start — seed from the playbook so the writer has guidance now
            insights = _seed_insights(cat_w)
            seeded_any = True
            written = _persist(ch_id, insights, seeded=True)
            emit(level="info", stage="learn",
                 message=f"{scope_label}: no analytics yet — seeded {written} "
                         f"playbook best-practice insight(s)",
                 data={"source": "playbook"})

        per_channel[str(ch_id)] = written
        total_written += written
        emit(progress=round(0.05 + 0.9 * (idx + 1) / n_scopes, 3))

    emit(level="success", stage="learn",
         message=f"Learning pass complete: {total_written} active insight(s) across "
                 f"{n_scopes} scope(s)" + (" (cold-start seeds in use)" if seeded_any else ""),
         data={"per_scope": per_channel}, progress=1.0)

    result: dict[str, Any] = {"insights": total_written, "scopes": per_channel}
    if not any_data:
        result["seeded"] = True
    return result
