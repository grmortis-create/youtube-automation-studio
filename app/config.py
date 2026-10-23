"""Central configuration & filesystem paths.

Settings resolve in this priority order (highest first):
  1. Environment variables  (e.g. YTA_OPENAI_API_KEY)
  2. config/settings.yaml    (user editable, git-ignored)
  3. Built-in defaults below

Provider API keys are looked up via `settings.key("openai")` etc. so the rest
of the app never has to know *where* a secret came from.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# ── Paths ────────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
WEB_DIR = ROOT / "web"
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"

OUTPUTS_DIR = DATA_DIR / "outputs"        # final rendered videos
ASSETS_DIR = DATA_DIR / "assets"          # generated images / b-roll / clips
VOICES_DIR = DATA_DIR / "voices"          # narration audio + word-timing json
THUMBS_DIR = DATA_DIR / "thumbnails"
MUSIC_DIR = DATA_DIR / "music"
LOGS_DIR = DATA_DIR / "logs"
RESEARCH_DIR = DATA_DIR / "research"
CLIPS_DIR = DATA_DIR / "clips"            # cut short-form clips (per platform)
EXPORTS_DIR = DATA_DIR / "exports"        # manual-post bundles (media + caption)
UPLOADS_DIR = ROOT / ".studio-uploads"    # user-imported source videos (e.g. Google Flow)
TRANSCRIPTS_DIR = DATA_DIR / "transcripts"  # cached word-level transcripts (one per source file)
FOUND_DIR = DATA_DIR / "found"            # clips the hunter downloaded from other sites
LIVE_DIR = DATA_DIR / "live"              # live-stream buffers + the moments cut from them

DB_PATH = DATA_DIR / "db.sqlite"
SETTINGS_FILE = CONFIG_DIR / "settings.yaml"

for _d in (DATA_DIR, OUTPUTS_DIR, ASSETS_DIR, VOICES_DIR, THUMBS_DIR,
           MUSIC_DIR, LOGS_DIR, RESEARCH_DIR, CLIPS_DIR, EXPORTS_DIR,
           UPLOADS_DIR, TRANSCRIPTS_DIR, FOUND_DIR, LIVE_DIR, CONFIG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ── Built-in defaults ────────────────────────────────────────────────────
DEFAULTS: dict[str, Any] = {
    "app_name": "YouTube Automation Studio",
    "host": "127.0.0.1",
    "port": 8099,
    # Local Asset Studio (image generation) — discovered in this environment.
    "asset_studio_url": "http://127.0.0.1:8777",
    "asset_studio_image_provider": "placeholder-image",  # always-available; swap to 'comfyui'/'diffusers'
    # Local Ollama (optional free LLM)
    "ollama_url": "http://127.0.0.1:11434",
    "ollama_model": "llama3.1",
    # Default creative knobs
    "default_voice": "en-US-AriaNeural",
    "default_language": "en",
    "long_resolution": [1920, 1080],
    "short_resolution": [1080, 1920],
    "long_fps": 30,
    "short_fps": 30,
    "max_short_seconds": 58,
    # Multi-Shorts: auto-cut ONE vertical Short per story/part of every long video
    # (each with a hook headline + a "watch the full video" CTA) to funnel Shorts
    # traffic into the main video. 0 = just one short; N = up to N shorts.
    "max_shorts": 8,
    "shorts_captions": True,                # big punchy captions drive Shorts retention
    "shorts_cta": "WATCH THE FULL VIDEO",
    # Free local Ollama and keyed APIs first; then FREE no-key Pollinations text;
    # template is the always-available last resort.
    # Groq 70B (free, reliable, best quality) first; Gemini next; local Ollama as an
    # offline fallback; then paid APIs; free Pollinations; deterministic template last.
    "llm_priority": ["groq", "gemini", "ollama", "openai", "anthropic", "pollinations", "template"],
    "groq_model": "openai/gpt-oss-120b",
    "groq_reasoning_effort": "low",
    "gemini_model": "gemini-3.6-flash",
    "tts_priority": ["edge", "pyttsx3"],
    "image_priority": ["pollinations", "asset_studio", "placeholder"],
    # Free, no-key real text-to-image. model: "flux" (quality) or "turbo" (fast).
    "pollinations_model": "flux",
    "pollinations_text_model": "openai",
    "pollinations_timeout": 60,
    "image_concurrency": 2,        # parallel image gens (low to avoid Pollinations 429s)
    "pollinations_retries": 4,     # retry-with-backoff on 429/5xx before any fallback
    # Target long-form length (YouTube algorithm favours 8-12 min for mid-rolls).
    "long_target_minutes": 10,
    "long_min_minutes": 8,
    "long_sections": 12,            # chunked-LLM section count (~12 × ~150 words ≈ 11 min)
    # Visual density — change the image every N seconds (playbook: 15-25s long-form).
    "long_seconds_per_image": 19,
    "short_seconds_per_image": 3,
    "max_images_per_section": 5,
    "max_images_total": 34,
    # Real-motion video b-roll (needs a Pexels/Pixabay key). Per-channel override.
    "video_broll": False,
    # Safety: never auto-publish public without explicit opt-in.
    "default_privacy": "private",   # private | unlisted | public
    "auto_publish": False,
    "require_review": True,
    # Full automation: when ON, videos YOU approve auto-upload to YouTube (the
    # scheduler also catches up any approved+ready videos). OFF by default.
    "auto_publish_approved": False,
    "scheduler_enabled": False,
    "publish_hour": 17,             # local hour to release scheduled uploads
    # Notifications (Discord / Telegram / Slack / generic webhook) on key events.
    "notify_webhook": "",
    "notify_type": "discord",
    "notify_on": ["ready", "published", "failed"],

    # ── Fully-generated mode: AI songs (sung vocals) + AI animation ─────────
    # For kids-song / animation channels. All providers are optional & paid; with
    # NO key the kids pipeline still produces a complete free video: TTS-read
    # lyrics + a cheerful royalty-free instrumental bed + animated cartoon stills.
    "song_priority": ["suno", "elevenlabs", "udio", "stability"],
    "suno_api_base": "https://api.sunoapi.org/api/v1",
    "song_target_seconds": 75,             # kids-song length when none is measured
    "kids_style": "nursery",
    "kids_scenes": 8,
    "kids_music_mood": "kids",             # royalty-free bed used in the free fallback
    # Character-CONSISTENCY layer (Google "Nano Banana" = Gemini 2.5 Flash Image).
    # Uses the existing Gemini key: lock the cast once, reuse on every scene/episode.
    "nano_banana_enabled": True,
    "nano_banana_model": "gemini-2.5-flash-image",
    # Fully AI-GENERATED video (image->video / text->video). Needs a key; without
    # one, scenes animate via lively Ken-Burns motion on generated cartoon stills.
    "ai_video_enabled": True,              # master switch (still needs a key to spend)
    "ai_video_priority": ["fal", "replicate", "runway", "minimax_h3"],
    # ── MiniMax H3 (local video generation through ComfyUI) ──────────────
    # Off by default: it renders on this machine's own GPU, which costs nothing
    # but is minutes-per-clip on an 8 GB card. Switch it on to test, and move
    # "minimax_h3" to the front of ai_video_priority to prefer it.
    "h3_enabled": False,
    "h3_comfy_url": "http://127.0.0.1:8188",   # the H3 ComfyUI (E:/comfyui-h3)
    "h3_steps": 20,                            # 25 was unstable on 8 GB
    "h3_timeout_seconds": 1800,                # a clip takes minutes, not seconds
    "h3_pixel_budget": 608 * 352,              # the tested 8 GB frame size
    "fal_video_model": "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
    "fal_text_video_model": "fal-ai/kling-video/v2.5-turbo/pro/text-to-video",
    # Vidu Reference-to-Video (via fal): consistent characters + motion in ONE call —
    # the all-in-one default kids animator (one locked cast ref animates every scene).
    "fal_reference_video_model": "fal-ai/vidu/reference-to-video",
    "kids_animator": "vidu_reference",
    "ai_video_seconds_per_clip": 5,        # length of each generated clip
    "ai_video_max_seconds": 60,            # hard per-video cap on generated seconds (cost guard)

    # ── AI / tech NEWS channels (kind="news"): LIVE current-events pipeline ──
    # Pulls real, current AI news (free RSS + Hacker News + Reddit), grounds the
    # script in the actual facts, and uses real article images. (X.com can be
    # added as a source via the paid X API / a nitter instance.)
    "news_query": "artificial intelligence",
    "news_stories": 14,           # stories per roundup video (~10 min long-form)
    "news_hours": 120,            # recency window (5 days)
    "news_format": "roundup",     # roundup | single
    # Narration pacing: trailing silence is trimmed to this uniform tail (seconds)
    # so concatenated sections feel tight + broadcast (fixes edge-TTS long pauses).
    "section_tail": 0.16,

    # ── Multi-platform publishing (YouTube / TikTok / Instagram / Facebook) ──
    "platforms_enabled": ["youtube", "tiktok", "instagram", "facebook"],
    "local_tz": "America/New_York",         # audience timezone for best-time scheduling
    "best_times_file": "best_times.json",
    "social_autopublish": False,            # master switch for scheduled social posting
    "social_publish_check_minutes": 5,      # scheduler cadence for due social posts
    "social_metrics_hour": 5,               # daily social-metrics sync hour (local)
    "manual_export_default": True,          # when no token, bundle for manual upload
    # Clip cutter (auto + manual)
    "clip_target_seconds": 30,
    "clip_min_seconds": 12,
    "clip_max_seconds": 60,
    "auto_clip_count": 5,                   # how many clips the auto-cutter proposes
    "clip_aspect": "9:16",                  # 9:16 | 1:1 | 16:9
    "clip_captions": True,
    "clip_caption_style": "karaoke",        # karaoke | block | none
    "clip_intro_seconds": 0.0,              # 0 = no auto intro card
    "clip_outro_seconds": 1.6,              # trailing CTA card length (0 = none)
    "clip_whisper": True,                   # transcribe imported clips (local faster-whisper, GPU)
    # Smart clip engine (vendored BridgeClip): AI moments, face-tracked 9:16, pro captions.
    "clip_engine": "smart",                 # smart | classic (blurred fill, no AI planner)
    "clip_caption_preset": "pop",           # pop|spotlight|impact|glow|boxed|sweep|editorial|hype|punch|neon|headline|paper|subtle
    "clip_layout": "auto",                  # auto (faces/splits/screens) | fill | fit
    "clip_pacing": "tight",                 # tight cuts dead air + filler words; natural keeps timing
    "clip_title_card": True,                # hook title card at the top of each clip
    # A/B testing (post 2 variants, keep the winner, iterate)
    "ab_enabled": True,
    "ab_variants": 2,
    "ab_gap_hours": 24,                     # stagger between variants
    "ab_decision_hours": 72,                # wait this long before picking a winner
    "ab_metric": "views",                   # winner metric: views | engagement_rate | watch_time_sec

    # ── Speech-to-text (faster-whisper, local) ───────────────────────────
    # GPU first: the RTX card transcribes an hour of speech in a few minutes with
    # large-v3 (already in the HF cache). CPU falls back to "small".
    "whisper_device": "auto",               # auto | cuda | cpu
    "whisper_model_gpu": "large-v3",
    "whisper_model_cpu": "small",
    "whisper_compute_cuda": "int8_float16", # ~1.6 GB VRAM for large-v3 — leaves room for ComfyUI
    "whisper_compute_cpu": "int8",

    # ── Source downloads (yt-dlp) ─────────────────────────────────────────
    "source_max_height": 1080,              # download cap; vertical sources keep their own shape

    # ── Clip Hunter: scheduled theme research → viral clips from other sites ──
    "hunt_limit": 30,                       # candidates kept per run (after ranking)
    "hunt_download": 6,                     # top-N downloaded automatically per run
    "hunt_max_age_hours": 72,               # only clips newer than this
    "hunt_max_duration": 180,               # seconds; longer finds are skipped
    "hunt_min_views": 0,
    "hunt_sources": ["youtube", "reddit", "news"],

    # ── Remix: a found clip → a postable short (new voice, captions, credit) ──
    "remix_voiceover": True,                # AI commentary over the clip (original audio ducked)
    "remix_voice": "en-US-AndrewMultilingualNeural",
    "remix_original_gain_db": -16.0,        # how far the source audio drops under the voice-over
    "remix_credit": True,                   # burn "🎥 @creator" so the source is always credited
    "remix_caption_style": "hormozi",

    # ── Long-form compilation agent ───────────────────────────────────────
    "compile_clip_count": 10,
    "compile_voice": "en-US-AndrewMultilingualNeural",
    "compile_music": True,

    # ── Live clipper ──────────────────────────────────────────────────────
    "live_segment_seconds": 4,              # HLS-style buffer segment length
    "live_buffer_minutes": 10,              # how much stream stays on disk
    "live_pre_seconds": 32,                 # cut starts this long before the chat peak
    "live_post_seconds": 12,                # …and ends this long after it
    "live_threshold": 3.0,                  # z-score of the moment signal that counts as "something happened"
    "live_cooldown_seconds": 90,            # no two moments closer than this
    "live_auto_render": True,               # render a vertical clip as soon as a moment is cut
    "live_enabled": True,                   # master switch: watch the channels on the watch list
    "hunt_enabled": True,                   # master switch: hunts run on their schedules
    # Pages shown in the menu (Settings → Features)
    "feature_create": True, "feature_clips": True, "feature_hunt": True, "feature_live": True,
}

# Map of provider-key-name -> environment variable that may hold it.
ENV_KEYS = {
    "openai": "YTA_OPENAI_API_KEY",
    "anthropic": "YTA_ANTHROPIC_API_KEY",
    "gemini": "YTA_GEMINI_API_KEY",
    "groq": "YTA_GROQ_API_KEY",
    "pexels": "YTA_PEXELS_API_KEY",
    "pixabay": "YTA_PIXABAY_API_KEY",
    # Paid AI-song (sung vocals) + fully-generated video providers (optional).
    "suno": "YTA_SUNO_API_KEY",
    "udio": "YTA_UDIO_API_KEY",
    "elevenlabs": "YTA_ELEVENLABS_API_KEY",
    "stability": "YTA_STABILITY_API_KEY",
    "fal": "YTA_FAL_API_KEY",
    "replicate": "YTA_REPLICATE_API_KEY",
    "runway": "YTA_RUNWAY_API_KEY",
    # Multi-platform social publishing (long-lived access tokens).
    "tiktok": "YTA_TIKTOK_TOKEN",
    "instagram": "YTA_INSTAGRAM_TOKEN",
    "facebook": "YTA_FACEBOOK_TOKEN",
    "meta": "YTA_META_TOKEN",              # shared Meta Graph token (IG + FB)
    # Free Twitch app (dev.twitch.tv) — unlocks "top clips" search for the hunter.
    "twitch": "YTA_TWITCH_CLIENT_ID",
    "twitch_secret": "YTA_TWITCH_CLIENT_SECRET",
    # Optional: OpenRouter (the original BridgeClip engine's provider).
    "openrouter": "YTA_OPENROUTER_API_KEY",
}


class Settings:
    """Lazy, file-backed settings with env override."""

    def __init__(self) -> None:
        self._file_cache: dict[str, Any] | None = None

    # -- file layer --------------------------------------------------------
    def _load_file(self) -> dict[str, Any]:
        if self._file_cache is None:
            if SETTINGS_FILE.exists():
                try:
                    self._file_cache = yaml.safe_load(SETTINGS_FILE.read_text("utf-8")) or {}
                except Exception:
                    self._file_cache = {}
            else:
                self._file_cache = {}
        return self._file_cache

    def reload(self) -> None:
        self._file_cache = None

    def save_file(self, data: dict[str, Any]) -> None:
        current = self._load_file()
        current.update(data)
        SETTINGS_FILE.write_text(yaml.safe_dump(current, sort_keys=False), "utf-8")
        self._file_cache = current

    # -- value access ------------------------------------------------------
    def get(self, name: str, default: Any = None) -> Any:
        env_name = f"YTA_{name.upper()}"
        if env_name in os.environ:
            return _coerce(os.environ[env_name])
        f = self._load_file()
        if name in f:
            return f[name]
        if name in DEFAULTS:
            return DEFAULTS[name]
        return default

    def key(self, provider: str) -> str | None:
        """Return an API key for a provider from env, then settings file."""
        env = ENV_KEYS.get(provider)
        if env and os.environ.get(env):
            return os.environ[env]
        keys = self._load_file().get("keys", {}) or {}
        val = keys.get(provider)
        return val or None

    def set_key(self, provider: str, value: str) -> None:
        f = self._load_file()
        f.setdefault("keys", {})[provider] = value
        self.save_file(f)

    def as_dict(self) -> dict[str, Any]:
        merged = dict(DEFAULTS)
        merged.update(self._load_file())
        # never leak raw secrets wholesale
        return merged


def _coerce(v: str) -> Any:
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        if "." in v:
            return float(v)
        return int(v)
    except ValueError:
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
