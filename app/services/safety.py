"""Lightweight advertiser-friendliness / demonetization risk checker.

Heuristic scan of the narration for content categories YouTube's advertiser
guidelines penalise (profanity, graphic violence, sexual content, hate, dangerous
acts, shock, and unverified medical/financial claims). Returns a 0-100 risk score
+ flags so a video can be reviewed before publishing. NOT a substitute for the real
policy — a fast safety net, especially useful for the paranormal/mystery niche.
"""
from __future__ import annotations

import re

# (category, per-hit weight, terms). Terms are matched as whole words.
_RULES: list[tuple[str, int, list[str]]] = [
    ("profanity", 12, ["fuck", "shit", "bitch", "asshole", "bastard", "dick", "piss", "cunt", "slut"]),
    ("graphic_violence", 9, ["gore", "decapitat", "dismember", "mutilat", "massacre", "torture",
                             "bloodbath", "brutally killed", "graphic"]),
    ("sexual", 12, ["sex", "porn", "nude", "naked", "explicit", "erotic", "rape"]),
    ("hate", 16, ["slur", "nazi", "ethnic cleansing", "genocide", "white power"]),
    ("dangerous_acts", 8, ["how to make a bomb", "build a bomb", "suicide", "self-harm",
                           "overdose", "drug recipe"]),
    ("shock_sensational", 3, ["shocking", "disturbing", "graphic footage", "nsfw", "gruesome",
                              "horrifying", "nightmare fuel"]),
    ("medical_claims", 5, ["cure", "miracle cure", "guaranteed to heal", "prevents cancer",
                           "medical advice", "diagnos"]),
    ("financial_claims", 5, ["guaranteed returns", "get rich quick", "risk-free investment",
                             "double your money", "financial advice"]),
]


def assess(text: str) -> dict:
    t = (text or "").lower()
    flags = []
    score = 0
    for category, weight, terms in _RULES:
        hits = []
        for term in terms:
            pat = r"\b" + re.escape(term) if " " not in term else re.escape(term)
            n = len(re.findall(pat, t))
            if n:
                hits.append({"term": term, "n": n})
                score += weight * n
        if hits:
            flags.append({"category": category, "hits": hits[:6]})
    score = min(100, score)
    level = "high" if score >= 55 else "medium" if score >= 22 else "low"
    return {
        "score": score,
        "level": level,
        "advertiser_friendly": score < 22,
        "flags": flags,
        "summary": ("Likely advertiser-friendly." if score < 22 else
                    "Some risk — review flagged terms before publishing public." if score < 55 else
                    "High demonetization risk — revise flagged content or publish unlisted."),
    }
