"""Publishing + scheduling + A/B orchestration across all platforms.

Ties together: Clip (media) → PlatformAdapter (the actual publish) → SocialPost
(state) → SocialMetric (performance) → A/B winner selection.

Design rules baked in from research:
  * Only YouTube + Facebook have native API scheduling; for TikTok + Instagram we
    self-schedule (hold the asset, fire publish at the target minute).
  * A/B ("post 2, keep the winner"): each variant is rendered FRESH from the clip
    with a different hook/first-frame text + caption — NEVER a recycled file — so
    the platforms don't suppress it as duplicate content (TikTok 0-views, IG
    50-80% penalty, YouTube "inauthentic content"). We clone the Clip per variant.
  * No token for a platform → the adapter bundles a manual-upload export; the post
    lands in status 'manual_ready' so the workflow still completes offline.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlmodel import select

from ..config import settings
from ..db import session_scope
from ..models import Clip, JobType, SocialMetric, SocialPost, Video
from . import besttime

_METRIC_COLS = {"views", "likes", "comments", "shares", "saves", "reach", "impressions",
                "watch_time_sec", "avg_watch_sec", "followers_gained", "engagement_rate"}


# ── helpers ────────────────────────────────────────────────────────────────
def _now() -> datetime:
    return datetime.utcnow()


def _iso_to_naive_utc(iso: str) -> datetime:
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if dt.tzinfo:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _get_post(post_id: int) -> SocialPost | None:
    with session_scope() as s:
        p = s.get(SocialPost, post_id)
        if p:
            s.expunge(p)
        return p


def _update_post(post_id: int, **fields) -> None:
    with session_scope() as s:
        p = s.get(SocialPost, post_id)
        if not p:
            return
        for k, v in fields.items():
            if k == "meta":
                p.meta = {**(p.meta or {}), **(v or {})}
            else:
                setattr(p, k, v)
        p.updated_at = _now()
        s.add(p)


# ── media resolution (render the clip if needed) ───────────────────────────
def resolve_media(post: SocialPost, *, emit=None) -> str | None:
    if post.media_path and Path(post.media_path).exists():
        return post.media_path
    if post.clip_id:
        with session_scope() as s:
            c = s.get(Clip, post.clip_id)
            out = c.out_path if c else None
            cid = c.id if c else None
        if out and Path(out).exists():
            return out
        if cid:
            from . import clipper
            r = clipper.render_clip(cid, emit=emit)
            return r.get("out_path")
    if post.video_id:
        with session_scope() as s:
            v = s.get(Video, post.video_id)
            return (v.short_path or v.video_path) if v else None
    return None


# ── create / schedule ──────────────────────────────────────────────────────
def create_post(*, platform: str, clip_id: int | None = None, video_id: int | None = None,
                account_id: int | None = None, media_path: str = "", title: str = "",
                caption: str = "", hashtags: list | None = None,
                scheduled_at: datetime | None = None, variant_group: str = "",
                variant_label: str = "", meta: dict | None = None) -> int:
    with session_scope() as s:
        p = SocialPost(platform=platform, clip_id=clip_id, video_id=video_id,
                       account_id=account_id, media_path=media_path or "",
                       title=title, caption=caption, hashtags=hashtags or [],
                       status="scheduled" if scheduled_at else "draft",
                       scheduled_at=scheduled_at, variant_group=variant_group,
                       variant_label=variant_label, meta=meta or {})
        s.add(p)
        s.flush()
        s.refresh(p)
        return p.id


def schedule_post(post_id: int, *, when_iso: str | None = None) -> dict:
    p = _get_post(post_id)
    if not p:
        raise ValueError("post not found")
    when = _iso_to_naive_utc(when_iso) if when_iso else \
        _iso_to_naive_utc(besttime.next_slot_iso(p.platform))
    _update_post(post_id, scheduled_at=when, status="scheduled")
    return {"post_id": post_id, "scheduled_at": when.isoformat(),
            "platform": p.platform}


def due_posts() -> list[int]:
    now = _now()
    with session_scope() as s:
        rows = s.exec(select(SocialPost).where(SocialPost.status == "scheduled")).all()
        return [p.id for p in rows if p.scheduled_at and p.scheduled_at <= now]


# ── publish ─────────────────────────────────────────────────────────────────
def publish_post(post_id: int, *, emit=None) -> dict:
    from .platforms import get_adapter
    post = _get_post(post_id)
    if not post:
        return {"status": "failed", "detail": "post not found"}
    _update_post(post_id, status="publishing")
    if emit:
        emit(level="info", stage="publish",
             message=f"Publishing to {post.platform} (post #{post_id})…")
    media = resolve_media(post, emit=emit)
    if not media or not Path(media).exists():
        _update_post(post_id, status="failed", error="no media to publish")
        return {"status": "failed", "detail": "no media"}
    post.media_path = media
    _update_post(post_id, media_path=media)

    try:
        adapter = get_adapter(post.platform)
        res = adapter.publish(post, media) or {}
    except Exception as e:  # noqa: BLE001 — adapters shouldn't raise, but never crash the job
        _update_post(post_id, status="failed", error=str(e)[:400])
        if emit:
            emit(level="error", stage="publish", message=f"{post.platform} publish failed: {e}")
        return {"status": "failed", "detail": str(e)}

    status = res.get("status", "failed")
    fields = {"status": status, "external_id": res.get("external_id", "") or "",
              "permalink": res.get("permalink", "") or "",
              "meta": {"publish_result": res}}
    if status == "published":
        fields["published_at"] = _now()
    if status == "failed":
        fields["error"] = str(res.get("detail", ""))[:400]
    _update_post(post_id, **fields)
    if emit:
        icon = {"published": "🚀", "scheduled": "🗓", "manual_ready": "📦"}.get(status, "⚠")
        emit(level="success" if status != "failed" else "warn", stage="publish",
             message=f"{icon} {post.platform}: {status} "
                     f"{res.get('permalink', '') or res.get('detail', '')}")
    return {"post_id": post_id, **res}


# ── A/B testing ─────────────────────────────────────────────────────────────
def _hook_variants(base_title: str, base_caption: str, n: int) -> list[str]:
    """N distinct first-frame hooks. Tries the LLM provider; falls back to templates.
    (The UI can always override with hand-written hooks.)"""
    base = (base_title or base_caption or "Watch this till the end").strip().rstrip(".!?")
    try:
        from ..providers import llm  # optional
        prompt = (f"Give {n} punchy, DISTINCT 3-6 word first-frame hooks (one per line, no numbering) "
                  f"for a short-form video about: {base}. Make each a different angle "
                  f"(question, bold claim, curiosity gap).")
        txt = llm.generate(prompt) if hasattr(llm, "generate") else ""
        lines = [l.strip(" -•\t") for l in (txt or "").splitlines() if l.strip()]
        if len(lines) >= n:
            return lines[:n]
    except Exception:
        pass
    templates = [base, f"You won't believe {base.lower()}", f"The truth about {base.lower()}",
                 f"Stop scrolling — {base}", f"Why {base.lower()}?", f"Nobody talks about {base.lower()}"]
    seen, out = set(), []
    for t in templates:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t[:80])
        if len(out) >= n:
            break
    return out


def _clone_clip(base_clip_id: int, *, title: str, cta: str = "") -> int:
    """Clone a Clip so each A/B variant renders FRESH with its own hook text baked
    in (anti-duplicate rule) — not a recycled file."""
    with session_scope() as s:
        b = s.get(Clip, base_clip_id)
        if not b:
            raise ValueError("base clip not found")
        c = Clip(source_video_id=b.source_video_id, source_path=b.source_path,
                 origin=b.origin, title=title, caption=title,
                 hashtags=list(b.hashtags or []), start_sec=b.start_sec, end_sec=b.end_sec,
                 aspect=b.aspect, score=b.score, auto=False, status="draft",
                 words=list(b.words or []),
                 options={**(b.options or {}), "heading": title, "cta": cta or (b.options or {}).get("cta", "")},
                 meta={"ab_variant_of": base_clip_id})
        s.add(c)
        s.flush()
        s.refresh(c)
        return c.id


def _compose_caption(base_caption: str, hook: str, hashtags: list | None) -> str:
    parts = [hook.strip()] if hook else []
    if base_caption and base_caption.strip() and base_caption.strip() != hook.strip():
        parts.append(base_caption.strip())
    tags = " ".join(h if h.startswith("#") else "#" + h.lstrip("#") for h in (hashtags or [])[:5])
    if tags:
        parts.append(tags)
    return "\n\n".join(parts)[:2200]


def create_ab_test(*, clip_id: int, platforms: list[str], variants: int | None = None,
                   base_title: str = "", base_caption: str = "", hashtags: list | None = None,
                   hooks: list | None = None, schedule: bool = True) -> dict:
    """Create an A/B test: `variants` fresh hook-variants of `clip_id`, each posted
    to every platform, staggered at each platform's best slot."""
    variants = int(variants or settings.get("ab_variants", 2))
    hooks = (hooks or _hook_variants(base_title, base_caption, variants))[:variants]
    gap = int(settings.get("ab_gap_hours", 24))
    group = uuid.uuid4().hex[:8]
    made: list[int] = []
    for vi, hook in enumerate(hooks):
        vclip = _clone_clip(clip_id, title=hook)
        for platform in platforms:
            when = None
            if schedule:
                after = _now() + timedelta(hours=gap * vi)
                slot = besttime.best_slot(platform, after=after)
                when = _iso_to_naive_utc(slot["iso"]) if slot else after
            pid = create_post(platform=platform, clip_id=vclip,
                              title=hook, caption=_compose_caption(base_caption, hook, hashtags),
                              hashtags=hashtags or [], scheduled_at=when,
                              variant_group=group, variant_label=f"V{vi + 1}",
                              meta={"ab": True, "vary": "hook", "hook": hook})
            made.append(pid)
    return {"group": group, "variants": len(hooks), "platforms": platforms, "post_ids": made}


def evaluate_ab(group: str) -> dict:
    """Pick the winner within each platform of an A/B group, once the decision
    window has passed and there's a published pair to compare."""
    metric = settings.get("ab_metric", "views")
    decide_after = timedelta(hours=int(settings.get("ab_decision_hours", 72)))
    with session_scope() as s:
        posts = s.exec(select(SocialPost).where(SocialPost.variant_group == group)).all()
        posts = [p for p in posts]
        for p in posts:
            s.expunge(p)
    by_platform: dict[str, list] = {}
    for p in posts:
        if p.status == "published":
            by_platform.setdefault(p.platform, []).append(p)

    results = {}
    for platform, group_posts in by_platform.items():
        if len(group_posts) < 2:
            continue
        oldest = min((p.published_at for p in group_posts if p.published_at), default=None)
        if not oldest or (_now() - oldest) < decide_after:
            results[platform] = {"status": "waiting", "decide_at": (oldest + decide_after).isoformat() if oldest else None}
            continue
        scored = [(p.id, _latest_metric(p.id, metric)) for p in group_posts]
        scored.sort(key=lambda x: x[1], reverse=True)
        winner = scored[0][0]
        for pid, _ in scored:
            _update_post(pid, is_winner=(pid == winner),
                         meta={"ab_metric": metric, "ab_metric_value": dict(scored).get(pid)})
        results[platform] = {"status": "decided", "winner_post_id": winner,
                             "metric": metric, "ranking": scored}
    return {"group": group, "results": results}


def _latest_metric(post_id: int, metric: str) -> float:
    with session_scope() as s:
        row = s.exec(select(SocialMetric).where(SocialMetric.post_id == post_id)
                     .order_by(SocialMetric.ts.desc())).first()
        if not row:
            return 0.0
        return float(getattr(row, metric, 0) or 0)


# ── metrics sync ────────────────────────────────────────────────────────────
def sync_metrics(post_id: int | None = None) -> dict:
    from .platforms import get_adapter
    with session_scope() as s:
        q = select(SocialPost).where(SocialPost.status == "published")
        if post_id:
            q = select(SocialPost).where(SocialPost.id == post_id)
        posts = [p for p in s.exec(q).all()]
        for p in posts:
            s.expunge(p)
    synced = 0
    for p in posts:
        try:
            data = get_adapter(p.platform).fetch_metrics(p) or {}
        except Exception:
            data = {}
        if not data:
            continue
        cols = {k: data.get(k, 0) for k in _METRIC_COLS}
        raw = {k: v for k, v in data.items() if k not in _METRIC_COLS}
        with session_scope() as s:
            s.add(SocialMetric(post_id=p.id, raw=raw,
                               **{k: (float(v) if "watch" in k or "rate" in k else int(v or 0))
                                  for k, v in cols.items()}))
        _update_post(p.id, meta={"metrics": cols})
        synced += 1
    return {"synced": synced}


# ── job handlers ────────────────────────────────────────────────────────────
def run_publish_job(job_id: int, params: dict, emit, cancelled) -> dict:
    params = params or {}
    action = params.get("action")
    ids = ([] if action == "due" else
           (params.get("post_ids") or ([params["post_id"]] if params.get("post_id") else [])))
    if action == "due":
        ids = due_posts()
    if not ids:
        emit(level="info", stage="publish", message="no posts to publish")
        return {"published": 0}
    done = []
    for i, pid in enumerate(ids):
        if cancelled():
            break
        emit(level="info", stage="publish", message=f"Post #{pid} ({i + 1}/{len(ids)})",
             progress=i / max(1, len(ids)))
        done.append(publish_post(pid, emit=emit))
    emit(level="success", stage="publish", message=f"Processed {len(done)} post(s)", progress=1.0)
    return {"published": len(done), "results": done}


def run_metrics_job(job_id: int, params: dict, emit, cancelled) -> dict:
    params = params or {}
    emit(level="info", stage="metrics", message="Syncing platform metrics…", progress=0.2)
    res = sync_metrics(params.get("post_id"))
    # evaluate any open A/B groups
    with session_scope() as s:
        groups = {p.variant_group for p in s.exec(
            select(SocialPost).where(SocialPost.variant_group != "")).all() if p.variant_group}
    decided = []
    for g in groups:
        try:
            r = evaluate_ab(g)
            if any(v.get("status") == "decided" for v in r["results"].values()):
                decided.append(g)
        except Exception:
            pass
    emit(level="success", stage="metrics",
         message=f"Synced {res['synced']} post(s); resolved {len(decided)} A/B group(s)", progress=1.0)
    return {**res, "ab_decided": decided}


def submit_publish(post_ids: list[int]) -> int:
    """Queue a publish job (used by the API 'publish now' button)."""
    from ..jobs import manager
    return manager.submit(JobType.PUBLISH, title=f"Publish {len(post_ids)} post(s)",
                          params={"post_ids": post_ids})
