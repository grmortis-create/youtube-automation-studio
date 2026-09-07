"""Multi-channel portfolio manager — keep / scale / pivot / kill.

`review_portfolio` scores EACH channel's published-video performance against the
viral playbook's targets, weighted by the algorithm-signal weights, into a single
``health_score`` (0..100). It then applies the portfolio decision policy and
persists the verdict on the Channel row plus a timestamped PortfolioReview log.

Decision policy
---------------
* published_count < trial_target_videos          -> WATCH  (still on trial)
* health >= 70                                   -> SCALE  (status SCALING, +cadence)
* 50 <= health < 70                              -> KEEP   (status ACTIVE)
* 30 <= health < 50                              -> PIVOT  (decision PIVOT + actions)
* health < 30                                    -> KILL   (status ARCHIVED)

Channels with no usable data are guarded into WATCH so a cold start never kills
a concept by accident.
"""
from __future__ import annotations

import statistics
from datetime import datetime
from typing import Any, Callable, Optional

from sqlmodel import select

from ..db import session_scope
from ..knowledge import playbook
from ..models import (
    AnalyticsSnapshot,
    Channel,
    ChannelStatus,
    PortfolioDecision,
    PortfolioReview,
    Video,
    VideoStatus,
)


# ── scoring metric definitions ─────────────────────────────────────────────
# Each scored dimension maps to an algorithm-signal keyword (so we can weight it
# by the playbook's researched signal weights) and a target/normaliser used to
# turn a raw measurement into a 0..1 sub-score.
#
# dimension -> (signal_keywords, kind)
#   kind "ratio_to_target": sub = clamp(value / target, 0, 1.2) capped at 1.0+bonus
#   kind "per_view_to_target": value already per-view, target is per-view
_DIM_SIGNALS = {
    "retention": ("average view duration", "% viewed", "audience retention", "session watch"),
    "comments": ("comments / shares / likes",),
    "shares": ("comments / shares / likes",),
    "returning": ("returning viewers",),
    "subs": ("subscribers gained",),
    "velocity": ("velocity in first hour", "first 24-48h"),
    "ctr": ("click-through rate", "thumbnail+title"),
}

_DEFAULT_SIGNAL_W = 0.4


def _signal_weights() -> dict[str, float]:
    """0..1 normalised weight per scored dimension, from playbook signal weights."""
    try:
        signals = playbook.algorithm_weights()
    except Exception:
        signals = {}
    sig_items = [(s.lower(), float(w)) for s, w in (signals or {}).items()]
    out: dict[str, float] = {}
    for dim, keywords in _DIM_SIGNALS.items():
        matched = [w for text, w in sig_items if any(k in text for k in keywords)]
        out[dim] = max(matched) if matched else _DEFAULT_SIGNAL_W
    return out


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def _safe_div(a: float, b: float, default: float = 0.0) -> float:
    return float(a) / float(b) if b else default


# ── per-channel measurement ────────────────────────────────────────────────
def _latest_snapshot(session, video_id: int) -> Optional[AnalyticsSnapshot]:
    rows = session.exec(
        select(AnalyticsSnapshot)
        .where(AnalyticsSnapshot.video_id == video_id)
        .order_by(AnalyticsSnapshot.ts.desc())
    ).all()
    return rows[0] if rows else None


def _measure_channel(session, channel: Channel) -> dict[str, Any]:
    """Aggregate published-video outcomes for a channel into per-dimension values
    plus raw counts. Returns a dict with everything review() needs."""
    vids = session.exec(
        select(Video).where(
            Video.channel_id == channel.id,
            Video.status == VideoStatus.PUBLISHED,
        )
    ).all()
    published_count = len(vids)

    avps: list[float] = []
    ctrs: list[float] = []
    comments_pv: list[float] = []
    shares_pv: list[float] = []
    subs_pv: list[float] = []
    total_views = 0
    videos_with_data = 0
    returning_share: list[float] = []

    for v in vids:
        snap = _latest_snapshot(session, v.id)
        if not snap or snap.views <= 0:
            continue
        videos_with_data += 1
        total_views += int(snap.views)
        if snap.avg_view_percentage:
            avps.append(float(snap.avg_view_percentage))
        if snap.ctr:
            ctrs.append(float(snap.ctr))
        comments_pv.append(_safe_div(snap.comments, snap.views))
        shares_pv.append(_safe_div(snap.shares, snap.views))
        subs_pv.append(_safe_div(snap.subscribers_gained, snap.views))
        # returning-viewer proxy: some analytics pulls stash it in raw
        rv = (snap.raw or {}).get("returning_viewer_pct")
        if isinstance(rv, (int, float)):
            returning_share.append(float(rv))

    def _mean(xs: list[float]) -> float:
        return statistics.mean(xs) if xs else 0.0

    return {
        "published_count": published_count,
        "videos_with_data": videos_with_data,
        "total_views": total_views,
        "avg_view_percentage": _mean(avps),
        "ctr": _mean(ctrs),
        "comments_per_view": _mean(comments_pv),
        "shares_per_view": _mean(shares_pv),
        "subs_per_view": _mean(subs_pv),
        "returning_pct": _mean(returning_share),
        "has_returning_data": bool(returning_share),
    }


# ── health score ───────────────────────────────────────────────────────────
def _health_score(metrics: dict[str, Any], targets: dict[str, Any],
                  weights: dict[str, float]) -> tuple[float, dict[str, float]]:
    """Weighted 0..100 health score. Returns (score, per-dimension sub-scores).

    Each sub-score is value/target clamped to 0..1 (slight over-performance is
    allowed to fully satisfy a dimension but not to dominate the average)."""
    target_avp = float(targets.get("long_avg_view_percentage", 50.0))
    target_ctr = float(targets.get("ctr_browse_min", 3.0))
    target_cpv = float(targets.get("comments_per_1k_views_good", 5.0)) / 1000.0
    # researched/heuristic targets for dimensions the playbook doesn't number:
    target_shares_pv = 0.003   # ~3 shares / 1k views is healthy
    target_subs_pv = 0.005     # ~5 subs / 1k views is healthy
    target_returning = 30.0    # 30% returning-viewer share is healthy
    # velocity proxy: total views relative to a "viable" floor per published video
    # (we can't see first-hour velocity here, so use views/video as a coarse proxy)

    subs: dict[str, float] = {}
    subs["retention"] = _clamp01(metrics["avg_view_percentage"] / target_avp) if target_avp else 0.0
    subs["ctr"] = _clamp01(metrics["ctr"] / target_ctr) if target_ctr else 0.0
    subs["comments"] = _clamp01(metrics["comments_per_view"] / target_cpv) if target_cpv else 0.0
    subs["shares"] = _clamp01(metrics["shares_per_view"] / target_shares_pv)
    subs["subs"] = _clamp01(metrics["subs_per_view"] / target_subs_pv)
    if metrics.get("has_returning_data"):
        subs["returning"] = _clamp01(metrics["returning_pct"] / target_returning)
    else:
        # no returning data -> proxy off retention (loyal audiences retain well)
        subs["returning"] = subs["retention"]
    # velocity proxy from average views per video, soft-capped at 1000 views
    views_per_video = _safe_div(metrics["total_views"], max(1, metrics["videos_with_data"]))
    subs["velocity"] = _clamp01(views_per_video / 1000.0)

    num = 0.0
    den = 0.0
    for dim, sub in subs.items():
        w = weights.get(dim, _DEFAULT_SIGNAL_W)
        num += w * sub
        den += w
    score = 100.0 * (num / den) if den else 0.0
    return round(score, 1), {k: round(v, 3) for k, v in subs.items()}


# ── decision policy ────────────────────────────────────────────────────────
def _decide(health: float) -> tuple[str, str]:
    """Map a health score to (PortfolioDecision, target ChannelStatus)."""
    if health >= 70:
        return PortfolioDecision.SCALE, ChannelStatus.SCALING
    if health >= 50:
        return PortfolioDecision.KEEP, ChannelStatus.ACTIVE
    if health >= 30:
        return PortfolioDecision.PIVOT, None  # status unchanged on pivot
    return PortfolioDecision.KILL, ChannelStatus.ARCHIVED


def _pivot_actions(metrics: dict[str, Any], subs: dict[str, float],
                   targets: dict[str, Any]) -> list[str]:
    """Concrete recommended actions for an underperforming (PIVOT) channel,
    targeted at whichever dimensions scored worst."""
    actions: list[str] = []
    ranked = sorted(subs.items(), key=lambda kv: kv[1])  # worst first
    advice = {
        "retention": "Rework the hook + first 30s and add pattern interrupts every 30-40s — "
                     "retention is the heaviest signal and is the weakest dimension here.",
        "ctr": "Redesign thumbnails (single high-contrast subject, 0-3 new words) and test "
               "stronger 'What If [Scenario]?' titles via Test & Compare.",
        "comments": "Switch to a sharp two-sided debate prompt at the value peak and pin a "
                    "question comment on publish to lift comment velocity.",
        "shares": "Engineer a quotable 'wow-fact' beat with a 'send this to someone who...' nudge.",
        "subs": "Move the subscribe ask to the value peak with an explicit cadence promise.",
        "returning": "Commit to a fixed-slot recurring series and chain end screens into the "
                     "series playlist to grow returning viewers.",
        "velocity": "Publish at the audience peak-online hour and notify the warm list in the "
                    "first minutes to improve first-hour velocity.",
    }
    for dim, _ in ranked[:3]:
        if dim in advice:
            actions.append(advice[dim])
    actions.append("Test a concept/angle pivot: try an adjacent What-If sub-theme or a sharper "
                   "visual style; treat the next batch as a fresh trial.")
    return actions


# ── public entry point ─────────────────────────────────────────────────────
def review_portfolio(job_id: int, params: dict, emit: Callable, cancelled: Callable) -> dict:
    """Score every channel, decide keep/scale/pivot/kill, persist & log."""
    emit(level="info", stage="portfolio", message="Reviewing channel portfolio", progress=0.02)

    targets = playbook.target_metrics()
    weights = _signal_weights()

    with session_scope() as s:
        channels = s.exec(select(Channel)).all()
        channel_ids = [c.id for c in channels]

    if not channel_ids:
        emit(level="warn", stage="portfolio", message="No channels to review", progress=1.0)
        return {"reviewed": 0, "decisions": {}}

    decisions: dict[str, str] = {}
    reviewed = 0
    n = len(channel_ids)

    for idx, ch_id in enumerate(channel_ids):
        if cancelled():
            emit(level="warn", stage="portfolio", message="Cancelled")
            break

        with session_scope() as s:
            channel = s.get(Channel, ch_id)
            if channel is None:
                continue
            metrics = _measure_channel(s, channel)
            trial_target = int(channel.trial_target_videos or 8)

            # ---- WATCH guards: on trial, or no usable data --------------
            if metrics["videos_with_data"] == 0:
                decision = PortfolioDecision.WATCH
                health = 0.0
                subs: dict[str, float] = {}
                reason = (f"No analytics yet ({metrics['published_count']} published, "
                          f"0 with data) — keep watching.")
                actions = ["Publish more videos and pull analytics before judging this concept."]
            elif metrics["published_count"] < trial_target:
                # still on trial — measure for visibility but don't act yet
                health, subs = _health_score(metrics, targets, weights)
                decision = PortfolioDecision.WATCH
                reason = (f"On trial: {metrics['published_count']}/{trial_target} videos "
                          f"published (health {health}). Decision deferred until trial completes.")
                actions = [f"Reach {trial_target} published videos to validate the concept "
                           f"(currently {metrics['published_count']})."]
            else:
                health, subs = _health_score(metrics, targets, weights)
                decision, new_status = _decide(health)
                if decision == PortfolioDecision.SCALE:
                    reason = (f"Health {health} >= 70 — outperforming. Scaling up: status SCALING, "
                              f"cadence raised.")
                    actions = ["Increase production cadence and double down on the winning format.",
                               "Clip more Shorts from top long-form moments to widen the funnel."]
                elif decision == PortfolioDecision.KEEP:
                    reason = f"Health {health} in 50-70 — performing. Keep producing at current cadence."
                    actions = ["Maintain cadence; iterate the weakest metric incrementally."]
                elif decision == PortfolioDecision.PIVOT:
                    reason = (f"Health {health} in 30-50 — underperforming. Pivot the concept/style "
                              f"before committing more budget.")
                    actions = _pivot_actions(metrics, subs, targets)
                else:  # KILL
                    reason = (f"Health {health} < 30 after {metrics['published_count']} videos — "
                              f"failing concept. Archiving.")
                    actions = ["Archive the concept; reallocate budget to healthier channels.",
                               "Salvage any individual high-retention topic for a different channel."]

            # ---- persist on the Channel row -----------------------------
            channel.health_score = health
            channel.decision = decision
            channel.decision_reason = reason
            channel.updated_at = datetime.utcnow()
            if decision == PortfolioDecision.SCALE:
                # bump cadence only on the transition INTO scaling so repeated
                # portfolio reviews don't ratchet a healthy channel up to the cap.
                if channel.status != ChannelStatus.SCALING:
                    channel.cadence_per_week = min(14, int(channel.cadence_per_week or 3) + 2)
                channel.status = ChannelStatus.SCALING
            elif decision == PortfolioDecision.KEEP:
                channel.status = ChannelStatus.ACTIVE
            elif decision == PortfolioDecision.KILL:
                channel.status = ChannelStatus.ARCHIVED
            # PIVOT and WATCH leave status untouched (still testing the concept)
            s.add(channel)

            # ---- write the timestamped review log -----------------------
            review = PortfolioReview(
                channel_id=ch_id,
                health_score=health,
                decision=decision,
                reason=reason,
                metrics={**metrics, "sub_scores": subs, "weights": weights},
                recommended_actions=actions,
            )
            s.add(review)

            ch_name = channel.name

        decisions[str(ch_id)] = decision
        reviewed += 1
        emit(level="success", stage="portfolio",
             message=f"{ch_name}: {decision.upper()} (health {health}) — {reason}",
             data={"channel_id": ch_id, "health": health, "decision": decision,
                   "actions": actions})
        emit(progress=round(0.05 + 0.9 * (idx + 1) / n, 3))

    # tally for the summary line
    tally: dict[str, int] = {}
    for d in decisions.values():
        tally[d] = tally.get(d, 0) + 1
    emit(level="success", stage="portfolio",
         message=f"Portfolio review complete: {reviewed} channel(s) — " +
                 ", ".join(f"{k}:{v}" for k, v in sorted(tally.items())),
         data={"tally": tally}, progress=1.0)

    return {"reviewed": reviewed, "decisions": decisions}
