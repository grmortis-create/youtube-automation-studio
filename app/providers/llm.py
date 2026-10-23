"""LLM providers — the "brain" that writes scripts, titles, research and
analysis for the studio.

Selection follows ``settings['llm_priority']`` (default:
``["ollama", "gemini", "groq", "openai", "anthropic", "template"]``) — i.e.
FREE / LOCAL backends first, paid cloud APIs next, and a deterministic
``template`` last-resort that is *always* available so the rest of the app can
always call an LLM without hard-failing.

Every concrete provider subclasses :class:`LLMProvider` and registers itself.
All network calls go through ``httpx`` (sync) with conservative timeouts and
are invoked from worker threads (the pipeline wraps blocking work with
``asyncio.to_thread``).  HTTP / API errors raise a clear ``LLMError`` so callers
can fall back to the next provider or to their own procedural path.

Public surface
--------------
* ``OllamaLLM``    — local Ollama server (free)
* ``GeminiLLM``    — Google Generative Language REST (needs ``gemini`` key)
* ``GroqLLM``      — Groq OpenAI-compatible API (needs ``groq`` key)
* ``OpenAILLM``    — OpenAI Chat Completions (needs ``openai`` key)
* ``AnthropicLLM`` — Anthropic Messages API (needs ``anthropic`` key)
* ``TemplateLLM``  — offline deterministic fallback (always available)
* ``complete(system, prompt, **kw)`` — module-level helper: pick + call
* ``best_real_llm()`` — the chosen non-template provider, or ``None``
"""
from __future__ import annotations

import json
import logging
import re

import httpx

from ..config import settings
from .base import LLMProvider, _by_name, pick, register

log = logging.getLogger("providers.llm")

# Shared, conservative timeouts.  A short connect timeout means an unreachable
# local server (Ollama) fails fast and we fall through to the next provider;
# a generous read timeout accommodates slow token generation.
_TIMEOUT = httpx.Timeout(connect=5.0, read=120.0, write=30.0, pool=5.0)
# A very short timeout used only by ``available()`` reachability probes.
_PROBE_TIMEOUT = httpx.Timeout(connect=2.0, read=3.0, write=3.0, pool=2.0)


class LLMError(RuntimeError):
    """Raised when an LLM backend fails so callers can fall back cleanly."""


# ── helpers ───────────────────────────────────────────────────────────────
def _json_instruction() -> str:
    """Appended to the system prompt when ``want_json`` and the backend has no
    native JSON mode, to coax raw JSON (no markdown fences)."""
    return (
        " You must respond with ONLY valid JSON. Do not wrap it in markdown "
        "code fences, and do not add any prose before or after the JSON."
    )


def _gemini_hint(r: "httpx.Response") -> str:
    """Google's 404 body names the replacement model — surface it verbatim."""
    try:
        msg = str(r.json().get("error", {}).get("message", ""))
    except ValueError:
        return "model retired"
    m = re.search(r"use\s+models/([\w.\-]+)", msg)
    return f"try gemini_model: {m.group(1)}" if m else (msg[:160] or "model retired")


# ── availability probe cache ───────────────────────────────────────────────
# A real network probe per provider, memoised for `_PROBE_TTL` seconds. Without
# this the panel reports "available" for any provider whose key is merely
# present, which is how a decommissioned model stayed invisible: the UI showed
# green while every single call 404'd and the pipeline quietly fell back to the
# offline template writer.
_PROBE_TTL = 300.0
_probe_cache: dict[str, tuple[float, bool, str]] = {}


def _probe(provider: "LLMProvider", fn) -> tuple[bool, str]:
    import time
    hit = _probe_cache.get(provider.name)
    now = time.time()
    if hit and now - hit[0] < _PROBE_TTL:
        return hit[1], hit[2]
    ok, reason = fn()
    _probe_cache[provider.name] = (now, ok, reason)
    if not ok:
        log.warning("llm provider %s unavailable: %s", provider.name, reason)
    return ok, reason


def invalidate_probes() -> None:
    """Drop the cached results so the next check re-probes (call after a settings save)."""
    _probe_cache.clear()


def _strip_code_fences(text: str) -> str:
    """Best-effort removal of ```json ... ``` fences some models still emit."""
    t = text.strip()
    if t.startswith("```"):
        # drop the opening fence line (``` or ```json) and the trailing fence
        t = re.sub(r"^```[a-zA-Z0-9_-]*\s*\n?", "", t)
        if t.endswith("```"):
            t = t[: -3]
    return t.strip()


# ── 1. Ollama (local, free) ────────────────────────────────────────────────
class OllamaLLM(LLMProvider):
    name = "ollama"
    free = True
    requires_key = None

    def _base(self) -> str:
        return str(settings.get("ollama_url", "http://127.0.0.1:11434")).rstrip("/")

    def _model(self) -> str:
        return str(settings.get("ollama_model", "llama3.1"))

    def available(self) -> tuple[bool, str]:
        # Cached like the rest: an absent local Ollama costs a 2s connect timeout,
        # and paying that on every settings render made the page look broken.
        return _probe(self, self._probe)

    def _probe(self) -> tuple[bool, str]:
        try:
            r = httpx.get(f"{self._base()}/api/tags", timeout=_PROBE_TIMEOUT)
            r.raise_for_status()
            return True, ""
        except Exception as e:  # noqa: BLE001
            return False, f"Ollama unreachable: {e}"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        sys_prompt = system + (_json_instruction() if want_json else "")
        body: dict = {
            "model": self._model(),
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(max_tokens),
            },
        }
        if want_json:
            # Ollama supports a native JSON output mode via format="json".
            body["format"] = "json"
        try:
            with httpx.Client(timeout=_TIMEOUT) as c:
                r = c.post(f"{self._base()}/api/chat", json=body)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError) as e:  # ValueError covers r.json() decode failures
            raise LLMError(f"Ollama request failed: {e}") from e
        # /api/chat returns {"message": {"role","content"}, ...}
        content = (data.get("message") or {}).get("content", "")
        if not content:
            raise LLMError(f"Ollama returned empty content: {data}")
        return _strip_code_fences(content) if want_json else content


# ── 2. Gemini (Google Generative Language REST) ─────────────────────────────
class GeminiLLM(LLMProvider):
    name = "gemini"
    free = False
    requires_key = "gemini"

    _DEFAULT_MODEL = "gemini-3.6-flash"   # override via settings 'gemini_model'
    _BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def _model(self) -> str:
        return str(settings.get("gemini_model", self._DEFAULT_MODEL))

    @property
    def _ENDPOINT(self) -> str:
        return f"{self._BASE}/{self._model()}:generateContent"

    def available(self) -> tuple[bool, str]:
        if not settings.key("gemini"):
            return False, "gemini API key not set"
        return _probe(self, self._probe)

    def _probe(self) -> tuple[bool, str]:
        """Confirm the configured model actually answers — a key alone proves nothing
        once Google retires a model (the old default 404'd for months in silence)."""
        # Ask for the model's metadata rather than a completion: it answers in
        # milliseconds and still 404s with the "use models/X instead" hint, whereas
        # generating even one token on a thinking model outruns the probe timeout.
        try:
            # Key in a header, never in the URL: httpx puts the URL into every
            # error message, which would write the key into logs and job history.
            with httpx.Client(timeout=_PROBE_TIMEOUT) as c:
                r = c.get(f"{self._BASE}/{self._model()}",
                          headers={"x-goog-api-key": settings.key("gemini") or ""})
            if r.status_code == 404:
                return False, f"model '{self._model()}' not available — {_gemini_hint(r)}"
            if r.status_code in (401, 403):
                return False, "gemini API key rejected"
            return True, ""
        except httpx.HTTPError as e:
            return False, f"gemini unreachable: {e}"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        key = settings.key("gemini")
        if not key:
            raise LLMError("gemini API key not set")
        # Gemini 3.x spends output tokens on internal thinking before it emits any
        # text, so a tight budget returns an empty part with finishReason MAX_TOKENS.
        gen_cfg: dict = {
            "temperature": float(temperature),
            "maxOutputTokens": max(1024, int(max_tokens) * 2),
        }
        if want_json:
            # Gemini supports a native structured-output MIME type.
            gen_cfg["responseMimeType"] = "application/json"
        body = {
            # Gemini uses a dedicated systemInstruction field.
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        try:
            with httpx.Client(timeout=_TIMEOUT) as c:
                r = c.post(self._ENDPOINT, headers={"x-goog-api-key": key}, json=body)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError) as e:  # ValueError covers r.json() decode failures
            raise LLMError(f"Gemini request failed: {str(e).replace(key, '***')}") from e
        try:
            candidates = data["candidates"]
            parts = candidates[0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Gemini returned unexpected shape: {data}") from e
        if not text:
            raise LLMError(f"Gemini returned empty content: {data}")
        return _strip_code_fences(text) if want_json else text


# ── 3. Groq (OpenAI-compatible) ─────────────────────────────────────────────
class GroqLLM(LLMProvider):
    name = "groq"
    free = False
    requires_key = "groq"

    _ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
    _MODELS_ENDPOINT = "https://api.groq.com/openai/v1/models"
    _MODEL = "openai/gpt-oss-120b"       # strong + reliable; override via settings 'groq_model'
    # Models that think before they answer: they spend the token budget on a
    # `reasoning` field first, so the budget must be raised and the effort capped
    # or `content` comes back empty with finish_reason "length".
    _REASONING = ("gpt-oss", "qwen3", "compound", "deepseek", "-r1")

    def _model(self) -> str:
        return str(settings.get("groq_model", self._MODEL))

    def _is_reasoning(self) -> bool:
        m = self._model().lower()
        return any(tag in m for tag in self._REASONING)

    def available(self) -> tuple[bool, str]:
        if not settings.key("groq"):
            return False, "groq API key not set"
        return _probe(self, self._probe)

    def _probe(self) -> tuple[bool, str]:
        """Ask Groq which models exist and confirm the configured one is among them."""
        try:
            with httpx.Client(timeout=_PROBE_TIMEOUT) as c:
                r = c.get(self._MODELS_ENDPOINT,
                          headers={"Authorization": f"Bearer {settings.key('groq')}"})
            if r.status_code in (401, 403):
                return False, "groq API key rejected"
            r.raise_for_status()
            ids = [m.get("id", "") for m in (r.json().get("data") or [])]
        except (httpx.HTTPError, ValueError) as e:
            return False, f"groq unreachable: {e}"
        if not ids:
            return False, "groq listed no models"
        if self._model() not in ids:
            chat = [i for i in ids if not any(
                t in i for t in ("whisper", "guard", "tts", "orpheus"))]
            return False, (f"model '{self._model()}' is retired — "
                           f"try groq_model: {chat[0] if chat else ids[0]}")
        return True, ""

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        key = settings.key("groq")
        if not key:
            raise LLMError("groq API key not set")
        sys_prompt = system + (_json_instruction() if want_json else "")
        reasoning = self._is_reasoning()
        body: dict = {
            "model": self._model(),
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": float(temperature),
            "max_tokens": int(max_tokens) * (2 if reasoning else 1),
        }
        if reasoning:
            body["reasoning_effort"] = str(settings.get("groq_reasoning_effort", "low"))
        if want_json:
            # OpenAI-compatible JSON mode.
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        import time as _time
        retries = max(1, int(settings.get("groq_retries", 5)))
        data = None
        for attempt in range(retries):
            try:
                with httpx.Client(timeout=_TIMEOUT) as c:
                    r = c.post(self._ENDPOINT, json=body, headers=headers)
                    # 404 / 400 are permanent (retired model, bad request). Retrying
                    # them only stalls the pipeline, so fail fast to the next provider.
                    if r.status_code in (400, 404):
                        _probe_cache.pop(self.name, None)
                        raise LLMError(f"Groq rejected model '{self._model()}': "
                                       f"{str(r.text)[:200]}")
                    # 429 (rate limit) / 5xx are transient — wait (honour Retry-After) and
                    # retry, so the chunked writer doesn't collapse to the short template.
                    if (r.status_code == 429 or r.status_code >= 500) and attempt < retries - 1:
                        ra = r.headers.get("retry-after", "")
                        try:
                            wait = float(ra)
                        except ValueError:
                            wait = 2.0 * (2 ** attempt)          # 2s, 4s, 8s, 16s…
                        _time.sleep(min(25.0, max(1.0, wait)))
                        continue
                    r.raise_for_status()
                    data = r.json()
                break
            except (httpx.HTTPError, ValueError) as e:  # ValueError covers r.json() decode failures
                if attempt < retries - 1:
                    _time.sleep(2.0 * (attempt + 1))
                    continue
                raise LLMError(f"Groq request failed: {e}") from e
        if data is None:
            raise LLMError("Groq request failed after retries (rate-limited)")
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Groq returned unexpected shape: {data}") from e
        if not text:
            if choice.get("finish_reason") == "length":
                raise LLMError(
                    f"Groq model '{self._model()}' spent the whole budget thinking — "
                    "raise max_tokens or lower groq_reasoning_effort")
            raise LLMError(f"Groq returned empty content: {data}")
        return _strip_code_fences(text) if want_json else text


# ── 4. OpenAI (Chat Completions) ────────────────────────────────────────────
class OpenAILLM(LLMProvider):
    name = "openai"
    free = False
    requires_key = "openai"

    _ENDPOINT = "https://api.openai.com/v1/chat/completions"
    _MODEL = "gpt-4.1-mini"

    def available(self) -> tuple[bool, str]:
        if settings.key("openai"):
            return True, ""
        return False, "openai API key not set"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        key = settings.key("openai")
        if not key:
            raise LLMError("openai API key not set")
        sys_prompt = system + (_json_instruction() if want_json else "")
        body: dict = {
            "model": self._MODEL,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": prompt},
            ],
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
        }
        if want_json:
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=_TIMEOUT) as c:
                r = c.post(self._ENDPOINT, json=body, headers=headers)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError) as e:  # ValueError covers r.json() decode failures
            raise LLMError(f"OpenAI request failed: {e}") from e
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"OpenAI returned unexpected shape: {data}") from e
        if not text:
            raise LLMError(f"OpenAI returned empty content: {data}")
        return _strip_code_fences(text) if want_json else text


# ── 5. Anthropic (Messages API) ─────────────────────────────────────────────
class AnthropicLLM(LLMProvider):
    """Anthropic Messages API (raw HTTP via httpx, per the slice contract).

    Wire format: ``POST https://api.anthropic.com/v1/messages`` with the
    ``x-api-key`` and ``anthropic-version`` headers.  The system prompt is a
    top-level ``system`` field (NOT a message), and the response text lives in
    ``content[].text`` for blocks of ``type == "text"``.
    """
    name = "anthropic"
    free = False
    requires_key = "anthropic"

    _ENDPOINT = "https://api.anthropic.com/v1/messages"
    _API_VERSION = "2023-06-01"
    _DEFAULT_MODEL = "claude-haiku-4-5-20251001"

    def _model(self) -> str:
        return str(settings.get("anthropic_model", self._DEFAULT_MODEL))

    def available(self) -> tuple[bool, str]:
        if settings.key("anthropic"):
            return True, ""
        return False, "anthropic API key not set"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        key = settings.key("anthropic")
        if not key:
            raise LLMError("anthropic API key not set")
        # Anthropic has no JSON-mode flag; we steer with a system instruction
        # and strip any stray fences from the reply.
        sys_prompt = system + (_json_instruction() if want_json else "")
        body = {
            "model": self._model(),
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "system": sys_prompt,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "x-api-key": key,
            "anthropic-version": self._API_VERSION,
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=_TIMEOUT) as c:
                r = c.post(self._ENDPOINT, json=body, headers=headers)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError) as e:  # ValueError covers r.json() decode failures
            raise LLMError(f"Anthropic request failed: {e}") from e
        # content is a list of blocks; concatenate the text blocks.
        try:
            blocks = data["content"]
            text = "".join(
                b.get("text", "") for b in blocks if b.get("type") == "text"
            )
        except (KeyError, TypeError) as e:
            raise LLMError(f"Anthropic returned unexpected shape: {data}") from e
        if not text:
            raise LLMError(f"Anthropic returned empty content: {data}")
        return _strip_code_fences(text) if want_json else text


# ── 5b. Pollinations (free, NO-KEY, OpenAI-compatible) ──────────────────────
class PollinationsLLM(LLMProvider):
    """Free, NO-KEY text generation via pollinations.ai (OpenAI-compatible).
    The recommended real-LLM default when no local Ollama / keyed API is set —
    it writes full-length scripts so videos hit the 8-12 minute target."""
    name = "pollinations"
    free = True
    requires_key = None
    ENDPOINT = "https://text.pollinations.ai/openai"

    def _model(self) -> str:
        return str(settings.get("pollinations_text_model", "openai"))

    def available(self) -> tuple[bool, str]:
        # Public free service; assume reachable and fall back on error at call time.
        return True, ""

    def complete(self, system: str, prompt: str, *, max_tokens: int = 4096,
                 temperature: float = 0.85, want_json: bool = False) -> str:
        sys_prompt = system + (_json_instruction() if want_json else "")
        body = {
            "model": self._model(),
            "messages": [{"role": "system", "content": sys_prompt},
                         {"role": "user", "content": prompt}],
            "temperature": temperature,
            "private": True,
            "referrer": "yt-automation-studio",
        }
        try:
            with httpx.Client(timeout=_TIMEOUT) as c:
                r = c.post(self.ENDPOINT, json=body)
                r.raise_for_status()
                data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise LLMError(f"Pollinations request failed: {e}") from e
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Pollinations returned unexpected shape: {str(data)[:200]}") from e
        if not content:
            raise LLMError("Pollinations returned empty content")
        return _strip_code_fences(content) if want_json else content


# ── 6. Template (offline, always available, last-resort) ────────────────────
class TemplateLLM(LLMProvider):
    """Deterministic, dependency-free fallback.

    This is NOT expected to write full scripts — the Script stage has its own
    procedural fallback.  It exists so ``pick("llm", ...)`` always returns
    *something* and module-level ``complete()`` never raises for lack of a
    backend.  When ``want_json`` is requested it returns a minimal but VALID
    JSON object derived from the prompt, so callers that ``json.loads()`` the
    result don't crash.
    """
    name = "template"
    free = True
    requires_key = None

    def available(self) -> tuple[bool, str]:
        return True, ""

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048,
                 temperature: float = 0.8, want_json: bool = False) -> str:
        # Derive a short, deterministic "headline" from the prompt.
        cleaned = " ".join(prompt.split())
        first_line = cleaned.split(".")[0].strip()
        snippet = first_line[:160] if first_line else cleaned[:160]
        if want_json:
            # A valid, minimal JSON object that loosely echoes the request.
            payload = {
                "ok": True,
                "provider": "template",
                "summary": snippet or "n/a",
                "items": [],
            }
            return json.dumps(payload, ensure_ascii=False)
        if not snippet:
            return "This is a placeholder response from the template LLM."
        return (
            f"{snippet}. "
            "(Generated by the offline template LLM — connect a real LLM "
            "provider for full-quality output.)"
        )


# ── module-level helpers ────────────────────────────────────────────────────
_LAST_USED = ["none"]


def chain(*, include_template: bool = True) -> list[LLMProvider]:
    """Every available LLM in priority order — not only the first one.

    ``pick()`` returns a single provider, so a caller that used it got no second
    chance when that provider failed mid-run. The whole point of a priority list
    is a chain, so build the chain and let callers walk it.
    """
    order = list(settings.get("llm_priority") or [])
    seen: set[str] = set()
    out: list[LLMProvider] = []
    for name in order:
        p = _by_name("llm", name)
        if p is None or p.name in seen:
            continue
        if p.name == "template" and not include_template:
            continue
        ok, _reason = p.available()
        if ok:
            seen.add(p.name)
            out.append(p)  # type: ignore[arg-type]
    return out


def complete(system: str, prompt: str, **kw) -> str:
    """Run the first LLM in the priority chain that answers.

    Walks the chain: when a backend errors (retired model, rate limit, network),
    the next one is tried. Raises :class:`LLMError` only when every backend failed.
    """
    providers = chain()
    if not providers:
        raise LLMError("no LLM provider available")
    errors: list[str] = []
    for p in providers:
        try:
            text = p.complete(system, prompt, **kw)
        except Exception as e:  # noqa: BLE001 — any backend fault falls through
            errors.append(f"{p.name}: {e}")
            log.warning("llm %s failed, falling through: %s", p.name, e)
            continue
        if text and text.strip():
            if errors:
                log.info("llm recovered on %s after %d failure(s)", p.name, len(errors))
            _LAST_USED[0] = p.name
            return text
        errors.append(f"{p.name}: empty response")
    raise LLMError("all LLM providers failed — " + " | ".join(errors[:4]))


def last_used() -> str:
    """Name of the provider the most recent :func:`complete` succeeded with."""
    return _LAST_USED[0]


def best_real_llm() -> LLMProvider | None:
    """Return the best available *real* LLM (never ``template``), or ``None``.

    The returned object is a facade that walks the whole chain on every call, so
    a stage that grabs it once still gets a fallback when the primary dies.
    """
    real = chain(include_template=False)
    if not real:
        return None
    return _ChainLLM(real)


class _ChainLLM(LLMProvider):
    """Presents a list of providers as one, trying each in turn."""
    free = True
    requires_key = None

    def __init__(self, providers: list[LLMProvider]) -> None:
        self._providers = providers
        self.name = providers[0].name

    def available(self) -> tuple[bool, str]:
        return True, ""

    def complete(self, system: str, prompt: str, **kw) -> str:
        errors: list[str] = []
        for p in self._providers:
            try:
                text = p.complete(system, prompt, **kw)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{p.name}: {e}")
                log.warning("llm %s failed, falling through: %s", p.name, e)
                continue
            if text and text.strip():
                self.name = p.name
                _LAST_USED[0] = p.name
                return text
            errors.append(f"{p.name}: empty response")
        raise LLMError("all LLM providers failed — " + " | ".join(errors[:4]))


# Register in a sensible default order; actual selection is driven by
# settings['llm_priority'], so this order is only a tie-breaker fallback.
register(OllamaLLM())
register(GeminiLLM())
register(GroqLLM())
register(OpenAILLM())
register(AnthropicLLM())
register(PollinationsLLM())
register(TemplateLLM())
