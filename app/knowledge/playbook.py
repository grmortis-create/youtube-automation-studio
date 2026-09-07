"""The viral playbook (researched) → reusable, condensed LLM directives.

This is the single source of "what makes a video go viral" used by the script
writer, title/thumbnail generators, the research stage and the learning loop.
Data lives in config/viral_playbook.json; this module loads it and renders
imperative instruction blocks + machine-readable targets/weights.
"""
from __future__ import annotations

import json
from functools import lru_cache

from ..config import CONFIG_DIR

_FALLBACK = {
    "niche_recommendation": {"top_pick": {"name": "What If / Hypothetical Scenarios"}, "alternatives": []},
    "hook_formulas": [], "retention_tactics": [], "engagement_tactics": [],
    "title_ctr": [], "thumbnail_ctr": [], "shorts": [], "algorithm_signals": [],
    "script_structure": {"long": [], "short": []}, "pacing": {},
    "first_hour_strategy": [], "mistakes_to_avoid": [],
}


@lru_cache
def get_playbook() -> dict:
    f = CONFIG_DIR / "viral_playbook.json"
    if f.exists():
        try:
            return json.loads(f.read_text("utf-8"))
        except Exception:
            pass
    return dict(_FALLBACK)


def niche_top_pick() -> dict:
    return (get_playbook().get("niche_recommendation") or {}).get("top_pick") or {}


def niche_alternatives() -> list[dict]:
    return (get_playbook().get("niche_recommendation") or {}).get("alternatives") or []


def algorithm_weights() -> dict[str, float]:
    out = {}
    for sig in get_playbook().get("algorithm_signals", []):
        out[sig.get("signal", "")[:60]] = float(sig.get("weight", 0))
    return out


def target_metrics() -> dict:
    """Numeric targets the learn loop scores videos against."""
    return {
        "long_avg_view_percentage": 50.0,
        "long_first30s_retention": 75.0,
        "short_view_through": 75.0,
        "target_wpm": int((get_playbook().get("pacing") or {}).get("target_words_per_minute", 160)),
        "long_form_minutes": (get_playbook().get("pacing") or {}).get("long_form_target_minutes", "8-12"),
        "ctr_browse_min": 3.0,
        "ctr_search_min": 4.5,
        "comments_per_1k_views_good": 5.0,
    }


def _lines(items, fmt):
    return "\n".join(fmt(x) for x in items)


def script_directives(fmt: str = "long") -> str:
    """Imperative rules injected into the script-writing system prompt."""
    pb = get_playbook()
    fmt = "short" if fmt == "short" else "long"
    structure = pb.get("script_structure", {}).get(fmt, [])
    pacing = pb.get("pacing", {})
    hooks = pb.get("hook_formulas", [])
    retention = pb.get("retention_tactics", [])
    engage = pb.get("engagement_tactics", [])
    mistakes = pb.get("mistakes_to_avoid", [])[:10]

    parts = []
    parts.append("=== VIRAL SCRIPT RULES (follow EXACTLY — these drive the algorithm) ===")
    parts.append(f"FORMAT: {fmt.upper()}")
    parts.append("\n# MANDATORY STRUCTURE (write the narration to hit each beat in order):")
    parts.append(_lines(structure, lambda s: f"  - {s}"))
    parts.append("\n# HOOK FORMULAS (use one for the cold open; the premise must BE the hook):")
    parts.append(_lines(hooks[:6], lambda h: f"  - {h.get('name')}: {h.get('template')}  [{h.get('when_to_use')}]"))
    parts.append("\n# RETENTION ENGINEERING (obey the cadences):")
    parts.append(_lines(retention, lambda r: f"  - {r.get('tactic')}: {r.get('how')} (cadence: {r.get('cadence')})"))
    parts.append("\n# ENGAGEMENT — pick ONE primary CTA at the mid-video value peak, plus a closing debate prompt:")
    parts.append(_lines(engage, lambda e: f"  - [{e.get('goal')}/{e.get('placement')}] {e.get('tactic')} e.g. \"{e.get('example_cta')}\""))
    parts.append("\n# PACING NUMBERS:")
    parts.append(f"  - {pacing.get('target_words_per_minute',160)} WPM (range {pacing.get('wpm_range','150-170')}); "
                 f"slow to {pacing.get('slow_to_on_key_sentence_wpm','130-150')} on the key reveal.")
    if fmt == "long":
        parts.append(f"  - Length {pacing.get('long_form_target_minutes','8-12')} min; biggest payoff after minute "
                     f"{pacing.get('long_form_biggest_payoff_after_minute',8)}; visual change every "
                     f"{pacing.get('long_form_visual_change_seconds','15-25')}s; pattern interrupt every "
                     f"{pacing.get('pattern_interrupt_cadence_seconds','30-40')}s; outro < {pacing.get('outro_seconds_max',10)}s.")
    else:
        parts.append(f"  - Length {pacing.get('shorts_length_seconds','15-30')}s; visual change every "
                     f"{pacing.get('short_scene_seconds',2)}s; LAST line must equal FIRST line for a seamless loop; "
                     f"end exactly when the payoff lands.")
    parts.append(f"  - Keep at least one OPEN LOOP live at all times; micro-payoff every "
                 f"{pacing.get('micro_payoff_cadence_seconds','20-40')}s; max dead air {pacing.get('max_dead_air_seconds',0.5)}s.")
    parts.append("\n# DO NOT (these tank reach):")
    parts.append(_lines(mistakes, lambda m: f"  - {m}"))
    return "\n".join(parts)


def title_directives() -> str:
    pb = get_playbook()
    patterns = pb.get("title_ctr", [])
    power = (pb.get("pacing") or {}).get("title_power_words", [])
    parts = ["# TITLE rules (high CTR without clickbait):"]
    parts.append(_lines(patterns, lambda t: f"  - {t.get('pattern')}  e.g. \"{t.get('example')}\""))
    if power:
        parts.append(f"  - Power words (use sparingly, max ONE ALL-CAPS word): {', '.join(power)}")
    parts.append("  - Front-load the keyword in the first ~45 characters; target 45-60 chars; never duplicate the thumbnail text.")
    return "\n".join(parts)


def thumbnail_directives() -> str:
    pb = get_playbook()
    principles = pb.get("thumbnail_ctr", [])
    parts = ["# THUMBNAIL rules:"]
    parts.append(_lines(principles, lambda p: f"  - {p.get('principle')}: {p.get('how')}"))
    parts.append("  - Thumbnail TEXT: 0-3 words, NEW info not in the title (e.g. 'GONE', 'WHY?'), thick high-contrast outline.")
    return "\n".join(parts)


def research_directives() -> str:
    pb = get_playbook()
    pick = niche_top_pick()
    parts = [f"# NICHE: {pick.get('name','')}",
             f"  WHY IT WINS: {pick.get('why','')}",
             f"  COMMENT DRIVER: {pick.get('comment_driver','')}",
             f"  VISUAL APPROACH: {pick.get('visual_approach','')}",
             "# TITLE PATTERNS to mine for ideas:"]
    parts.append(_lines(pb.get("title_ctr", []), lambda t: f"  - {t.get('pattern')}"))
    examples = pick.get("example_titles", [])
    if examples:
        parts.append("# Example proven titles to emulate (don't copy):")
        parts.append(_lines(examples, lambda e: f"  - {e}"))
    parts.append("Each idea must have a built-in curiosity gap + a two-sided debate angle for comments.")
    return "\n".join(parts)


def full_directives(fmt: str = "long") -> str:
    return "\n\n".join([script_directives(fmt), title_directives(), thumbnail_directives()])
