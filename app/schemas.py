"""Request bodies for the REST API (responses reuse the SQLModel tables)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel


class ChannelCreate(BaseModel):
    name: str
    niche: str = ""
    concept: str = ""
    description: str = ""
    language: str = "en"
    persona: str = ""
    target_audience: str = ""
    default_voice: Optional[str] = None
    visual_style: Optional[str] = None
    cadence_per_week: int = 3
    status: Optional[str] = None
    priority: int = 1
    trial_target_videos: int = 8


class ChannelUpdate(BaseModel):
    name: Optional[str] = None
    niche: Optional[str] = None
    concept: Optional[str] = None
    description: Optional[str] = None
    language: Optional[str] = None
    persona: Optional[str] = None
    target_audience: Optional[str] = None
    default_voice: Optional[str] = None
    visual_style: Optional[str] = None
    cadence_per_week: Optional[int] = None
    status: Optional[str] = None
    decision: Optional[str] = None
    decision_reason: Optional[str] = None
    priority: Optional[int] = None
    trial_target_videos: Optional[int] = None
    youtube_channel_id: Optional[str] = None
    settings: Optional[dict[str, Any]] = None


class VideoCreate(BaseModel):
    channel_id: int
    topic: Optional[str] = None          # if omitted, the script stage auto-picks one
    title: Optional[str] = None
    fmt: str = "long"                    # 'long' | 'short'
    publish: bool = False                # attempt YouTube upload at end of pipeline
    privacy: Optional[str] = None        # private | unlisted | public
    make_short: Optional[bool] = None    # derive a Short from a long video
    research_topic_id: Optional[int] = None
    stop_after: Optional[str] = None     # build only this far, then pause for review
    params: dict[str, Any] = {}


class ResearchRequest(BaseModel):
    channel_id: int
    n: int = 10


class ProduceTopicRequest(BaseModel):
    fmt: str = "long"
    publish: bool = False


class AutopilotRequest(BaseModel):
    channel_id: int
    count: int = 1
    fmt: str = "long"
    publish: bool = False


class AnalyticsPullRequest(BaseModel):
    channel_id: Optional[int] = None


class UploadRequest(BaseModel):
    privacy: str = "private"
    publish_short: bool = True


class ApproveRequest(BaseModel):
    privacy: Optional[str] = None
    publish_short: bool = True
    schedule_at: Optional[datetime] = None


class BulkProduceRequest(BaseModel):
    count: int = 3
    fmt: str = "long"
    publish: bool = False


class SettingsUpdate(BaseModel):
    values: dict[str, Any]


class KeyUpdate(BaseModel):
    provider: str
    value: str


class InsightUpdate(BaseModel):
    active: Optional[bool] = None
    weight: Optional[float] = None
