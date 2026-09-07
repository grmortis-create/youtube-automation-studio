"""SQLModel database schema — the central data contract for the whole app.

Status string-constants are used instead of SQL enums to keep migrations
painless. JSON columns hold structured blobs (lists/dicts).
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, Column, Text
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.utcnow()


# ── status constants ─────────────────────────────────────────────────────
class VideoStatus:
    IDEA = "idea"
    SCRIPTED = "scripted"
    VOICED = "voiced"
    ASSEMBLED = "assembled"
    READY = "ready"             # rendered + thumbnail, awaiting (review/)upload
    SCHEDULED = "scheduled"
    UPLOADING = "uploading"
    PUBLISHED = "published"
    FAILED = "failed"
    ALL = [IDEA, SCRIPTED, VOICED, ASSEMBLED, READY, SCHEDULED, UPLOADING, PUBLISHED, FAILED]


class JobStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobType:
    PIPELINE = "pipeline"        # full idea→render(→upload)
    RESEARCH = "research"        # topic ideation
    ANALYTICS = "analytics"      # pull stats
    LEARN = "learn"              # analyse + produce insights
    UPLOAD = "upload"            # upload an already-rendered video
    PORTFOLIO = "portfolio"      # score all channels, keep/scale/pivot/kill
    CLIP = "clip"                # cut / render a short-form clip
    PUBLISH = "publish"          # publish a social post to a platform
    SOCIAL_METRICS = "social_metrics"  # pull cross-platform post metrics
    SCENE_IMAGE = "scene_image"  # regenerate ONE scene's picture
    COPILOT = "copilot"          # an AI co-pilot turn that runs tools


class ChannelStatus:
    """Lifecycle of a channel concept in the portfolio."""
    EXPERIMENTAL = "experimental"   # newly-launched concept on trial
    ACTIVE = "active"               # validated, in steady production
    SCALING = "scaling"             # winner — increased cadence
    PAUSED = "paused"               # temporarily halted
    ARCHIVED = "archived"           # dropped concept (kept for records)
    ALL = [EXPERIMENTAL, ACTIVE, SCALING, PAUSED, ARCHIVED]


class PortfolioDecision:
    WATCH = "watch"      # not enough data yet
    KEEP = "keep"        # performing — continue
    SCALE = "scale"      # outperforming — invest more
    PIVOT = "pivot"      # underperforming — change concept/niche/style
    KILL = "kill"        # failing — archive the concept


# ── tables ───────────────────────────────────────────────────────────────
class Channel(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    niche: str = ""
    description: str = ""
    language: str = "en"
    persona: str = ""                       # narration voice/personality brief
    target_audience: str = ""
    default_voice: str = "en-US-AriaNeural"
    visual_style: str = "clean modern, high-contrast, cinematic"
    youtube_channel_id: Optional[str] = None
    cadence_per_week: int = 3
    # Content TYPE — selects which production pipeline runs for this channel:
    #   documentary | asmr  -> narration (TTS) + stills + optional real b-roll
    #   kids_song           -> AI song (sung vocals) + AI animation + sing-along captions
    kind: str = Field(default="documentary", index=True)

    # ── portfolio lifecycle (multi-channel keep / scale / pivot / kill) ──
    concept: str = Field(default="", sa_column=Column(Text))   # the hypothesis being tested
    status: str = Field(default=ChannelStatus.EXPERIMENTAL, index=True)
    decision: str = "watch"                  # see PortfolioDecision
    decision_reason: str = Field(default="", sa_column=Column(Text))
    health_score: float = 0.0                # 0..100, computed by the portfolio manager
    priority: int = 1                        # production-budget weighting among channels
    trial_target_videos: int = 8             # videos to publish before judging the concept
    is_default: bool = False

    avatar_path: Optional[str] = None
    banner_path: Optional[str] = None
    settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PortfolioReview(SQLModel, table=True):
    """A timestamped portfolio-level decision log so we keep a history of which
    channel concepts were kept, scaled, pivoted or killed and why."""
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: int = Field(foreign_key="channel.id", index=True)
    ts: datetime = Field(default_factory=utcnow)
    health_score: float = 0.0
    decision: str = PortfolioDecision.WATCH
    reason: str = Field(default="", sa_column=Column(Text))
    metrics: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    recommended_actions: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class Video(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: Optional[int] = Field(default=None, foreign_key="channel.id", index=True)
    title: str = ""
    description: str = Field(default="", sa_column=Column(Text))
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    topic: str = ""
    fmt: str = "long"                        # 'long' | 'short'
    status: str = Field(default=VideoStatus.IDEA, index=True)
    hook: str = ""
    style: str = ""
    duration_sec: float = 0.0

    video_path: Optional[str] = None
    short_path: Optional[str] = None
    thumbnail_path: Optional[str] = None

    youtube_video_id: Optional[str] = None
    privacy: str = "private"
    approved: bool = Field(default=False, index=True)   # human-approved for auto-upload
    approved_at: Optional[datetime] = None
    scheduled_at: Optional[datetime] = None
    published_at: Optional[datetime] = None

    research_topic_id: Optional[int] = Field(default=None, foreign_key="researchtopic.id")
    insights_used: list[int] = Field(default_factory=list, sa_column=Column(JSON))
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Script(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="video.id", index=True)
    title_options: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    hook: str = Field(default="", sa_column=Column(Text))
    # sections: [{heading, narration, visual_prompt, broll_keywords:[..], seconds}]
    sections: list[dict] = Field(default_factory=list, sa_column=Column(JSON))
    full_narration: str = Field(default="", sa_column=Column(Text))
    description: str = Field(default="", sa_column=Column(Text))
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    hashtags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    cta: str = ""
    word_count: int = 0
    model_used: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class Asset(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: Optional[int] = Field(default=None, foreign_key="video.id", index=True)
    kind: str = "image"                       # image|audio|music|subtitle|thumbnail|clip|video
    path: str = ""
    prompt: str = Field(default="", sa_column=Column(Text))
    provider: str = ""
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class Job(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = JobType.PIPELINE
    title: str = ""
    channel_id: Optional[int] = Field(default=None, foreign_key="channel.id")
    video_id: Optional[int] = Field(default=None, foreign_key="video.id", index=True)
    status: str = Field(default=JobStatus.QUEUED, index=True)
    progress: float = 0.0                     # 0..1
    current_stage: str = ""
    params: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    result: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(default_factory=utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class JobEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(foreign_key="job.id", index=True)
    ts: datetime = Field(default_factory=utcnow)
    level: str = "info"                       # debug|info|warn|error|success
    stage: str = ""
    message: str = Field(default="", sa_column=Column(Text))
    data: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class AnalyticsSnapshot(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    video_id: int = Field(foreign_key="video.id", index=True)
    ts: datetime = Field(default_factory=utcnow)
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    watch_time_minutes: float = 0.0
    avg_view_duration_sec: float = 0.0
    avg_view_percentage: float = 0.0
    impressions: int = 0
    ctr: float = 0.0                          # click-through-rate %
    subscribers_gained: int = 0
    estimated_minutes_watched: float = 0.0
    raw: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class ChannelAnalyticsSnapshot(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: int = Field(foreign_key="channel.id", index=True)
    ts: datetime = Field(default_factory=utcnow)
    subscribers: int = 0
    total_views: int = 0
    total_watch_time_minutes: float = 0.0
    raw: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))


class Insight(SQLModel, table=True):
    """A learned, machine- and human-readable lesson that steers future videos."""
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: Optional[int] = Field(default=None, foreign_key="channel.id", index=True)
    video_id: Optional[int] = Field(default=None, foreign_key="video.id")
    category: str = "general"                 # hook|title|topic|length|thumbnail|timing|pacing|cta|general
    statement: str = Field(default="", sa_column=Column(Text))
    recommendation: str = Field(default="", sa_column=Column(Text))
    evidence: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    confidence: float = 0.5                   # 0..1
    weight: float = 1.0                       # how strongly to apply
    applied_count: int = 0
    active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class ResearchTopic(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: Optional[int] = Field(default=None, foreign_key="channel.id", index=True)
    title: str = ""
    angle: str = Field(default="", sa_column=Column(Text))
    rationale: str = Field(default="", sa_column=Column(Text))
    keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    fmt: str = "long"                         # suggested format
    trend_score: float = 0.0                  # 0..100
    competition: float = 0.0                  # 0..100 (lower better)
    opportunity: float = 0.0                  # derived score
    source: str = ""
    status: str = "suggested"                 # suggested|queued|used|rejected
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=utcnow)


# ── multi-platform social publishing + clip cutter ─────────────────────────
class SocialAccount(SQLModel, table=True):
    """A posting destination on one platform (connected via token, or manual)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    channel_id: Optional[int] = Field(default=None, foreign_key="channel.id", index=True)
    platform: str = Field(default="youtube", index=True)   # youtube|tiktok|instagram|facebook
    handle: str = ""                          # @handle / page name shown in the UI
    display_name: str = ""
    external_id: str = ""                      # platform user/page/account id
    status: str = "manual"                     # connected|manual|disconnected|error
    auto_publish: bool = False                 # per-account autopilot toggle
    settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Clip(SQLModel, table=True):
    """A short-form clip cut from a source video (studio-rendered OR imported)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    source_video_id: Optional[int] = Field(default=None, foreign_key="video.id", index=True)
    source_path: str = ""                      # absolute path to the source .mp4
    origin: str = "studio"                     # studio|import|flow
    title: str = ""
    caption: str = Field(default="", sa_column=Column(Text))
    hashtags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    start_sec: float = 0.0
    end_sec: float = 0.0
    aspect: str = "9:16"                       # 9:16|1:1|16:9
    status: str = Field(default="draft", index=True)   # draft|rendering|ready|failed
    out_path: Optional[str] = None
    score: float = 0.0                         # 0..100 clip-worthiness
    auto: bool = True                          # auto-suggested vs hand-made
    options: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    words: list[dict] = Field(default_factory=list, sa_column=Column(JSON))  # clip-relative timings
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SocialPost(SQLModel, table=True):
    """One publish (or scheduled publish) of a clip/video to one platform.
    A/B variants share a ``variant_group``; the winner gets ``is_winner=True``."""
    id: Optional[int] = Field(default=None, primary_key=True)
    clip_id: Optional[int] = Field(default=None, foreign_key="clip.id", index=True)
    video_id: Optional[int] = Field(default=None, foreign_key="video.id", index=True)
    account_id: Optional[int] = Field(default=None, foreign_key="socialaccount.id", index=True)
    platform: str = Field(default="youtube", index=True)
    media_path: str = ""
    title: str = ""
    caption: str = Field(default="", sa_column=Column(Text))
    hashtags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    status: str = Field(default="draft", index=True)   # draft|scheduled|publishing|published|failed|manual_ready
    scheduled_at: Optional[datetime] = Field(default=None, index=True)
    published_at: Optional[datetime] = None
    external_id: str = ""                       # platform post/video id
    permalink: str = ""
    variant_group: str = Field(default="", index=True)
    variant_label: str = ""
    is_winner: Optional[bool] = None
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    meta: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class SocialMetric(SQLModel, table=True):
    """A timestamped metrics snapshot for one SocialPost (platform-agnostic)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    post_id: int = Field(foreign_key="socialpost.id", index=True)
    ts: datetime = Field(default_factory=utcnow)
    views: int = 0
    likes: int = 0
    comments: int = 0
    shares: int = 0
    saves: int = 0
    reach: int = 0
    impressions: int = 0
    watch_time_sec: float = 0.0
    avg_watch_sec: float = 0.0
    followers_gained: int = 0
    engagement_rate: float = 0.0
    raw: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
