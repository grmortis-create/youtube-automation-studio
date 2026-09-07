"""Provider capability contracts + a registry that selects the best
*available* backend per capability, honouring a free-first priority order.

Capabilities:
  llm      -> text generation (scripts, research, analysis)
  tts      -> narration audio + word-level timing
  image    -> still images (backgrounds, b-roll, thumbnail bases)
  stock    -> stock footage / photos lookup (optional)

Each concrete provider subclasses the matching ABC and registers itself by
appending an instance to `REGISTRY[capability]`. `pick()` returns the first
available provider following the configured priority list, else the first
available one, else None.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# ── result types ─────────────────────────────────────────────────────────
@dataclass
class WordMark:
    word: str
    start: float          # seconds
    end: float


@dataclass
class TTSResult:
    audio_path: str
    duration: float
    words: list[WordMark] = field(default_factory=list)
    provider: str = ""


@dataclass
class ImageResult:
    path: str
    provider: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


# ── base provider ────────────────────────────────────────────────────────
class Provider:
    capability: str = ""
    name: str = "base"
    free: bool = True
    requires_key: str | None = None       # provider-key name, if any

    def available(self) -> tuple[bool, str]:
        """Return (is_available, human_reason)."""
        return True, ""

    def info(self) -> dict[str, Any]:
        ok, reason = self.available()
        return {
            "capability": self.capability,
            "name": self.name,
            "free": self.free,
            "requires_key": self.requires_key,
            "available": ok,
            "reason": reason,
        }


class LLMProvider(Provider):
    capability = "llm"

    def complete(self, system: str, prompt: str, *,
                 max_tokens: int = 2048, temperature: float = 0.8,
                 want_json: bool = False) -> str:
        raise NotImplementedError


class TTSProvider(Provider):
    capability = "tts"

    def synthesize(self, text: str, out_path: str, *,
                   voice: str | None = None, rate: str | None = None,
                   pitch: str | None = None) -> TTSResult:
        raise NotImplementedError

    def voices(self) -> list[dict]:
        return []


class ImageProvider(Provider):
    capability = "image"

    def generate(self, prompt: str, out_path: str, *,
                 width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        raise NotImplementedError


class StockProvider(Provider):
    capability = "stock"

    def search_image(self, query: str, out_path: str, *,
                     orientation: str = "landscape") -> ImageResult | None:
        raise NotImplementedError


# ── registry ─────────────────────────────────────────────────────────────
REGISTRY: dict[str, list[Provider]] = {"llm": [], "tts": [], "image": [], "stock": []}


def register(p: Provider) -> Provider:
    REGISTRY.setdefault(p.capability, []).append(p)
    return p


def _by_name(cap: str, name: str) -> Provider | None:
    for p in REGISTRY.get(cap, []):
        if p.name == name:
            return p
    return None


def pick(capability: str, priority: list[str] | None = None) -> Provider | None:
    """First available provider following `priority`, else first available."""
    providers = REGISTRY.get(capability, [])
    if priority:
        for name in priority:
            p = _by_name(capability, name)
            if p:
                ok, _ = p.available()
                if ok:
                    return p
    for p in providers:
        ok, _ = p.available()
        if ok:
            return p
    return None


def list_providers(capability: str | None = None) -> list[dict]:
    caps = [capability] if capability else list(REGISTRY.keys())
    out = []
    for cap in caps:
        for p in REGISTRY.get(cap, []):
            out.append(p.info())
    return out


_LOADED = False


def ensure_loaded() -> None:
    """Import provider modules so they self-register (idempotent + resilient:
    a module an agent hasn't delivered yet won't break the others)."""
    global _LOADED
    if _LOADED:
        return
    for mod in ("image", "llm", "tts", "stock"):
        try:
            __import__(f"{__package__}.{mod}")
        except Exception as e:  # noqa: BLE001
            import logging
            logging.getLogger("providers").warning("provider module %s not loaded: %s", mod, e)
    _LOADED = True
