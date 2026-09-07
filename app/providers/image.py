"""Image providers.

Primary: the local **Asset Studio** HTTP API (discovered at 127.0.0.1:8777).
  POST /api/jobs  {stage:"image2d", provider_id, params, inputs:[]}
  GET  /api/jobs/<id>  -> poll until status=="succeeded"; result = outputs[0].path

Fallback: a pure-Pillow procedural generator that is ALWAYS available (offline),
so the pipeline can never hard-fail for lack of a picture.
"""
from __future__ import annotations

import io
import math
import re
import time
from pathlib import Path
from urllib.parse import quote

import httpx
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat

from ..config import settings
from .base import ImageProvider, ImageResult, register


def _round64(n: int) -> int:
    n = max(256, min(2048, int(round(n / 64.0) * 64)))
    return n


class AssetStudioImage(ImageProvider):
    name = "asset_studio"
    free = True
    requires_key = None

    def _base(self) -> str:
        return str(settings.get("asset_studio_url")).rstrip("/")

    def _provider_id(self) -> str:
        return str(settings.get("asset_studio_image_provider", "placeholder-image"))

    def available(self) -> tuple[bool, str]:
        try:
            r = httpx.get(f"{self._base()}/api/providers", params={"stage": "image2d"}, timeout=4)
            r.raise_for_status()
            pid = self._provider_id()
            for p in r.json():
                if p.get("id") == pid:
                    if p.get("available"):
                        return True, ""
                    return False, p.get("available_reason", "provider not available")
            # configured provider missing -> any available one still lets us run
            if any(p.get("available") for p in r.json()):
                return True, "configured provider missing; another is available"
            return False, "no image2d provider available"
        except Exception as e:
            return False, f"Asset Studio unreachable: {e}"

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        base = self._base()
        pid = self._provider_id()
        params = {
            "prompt": prompt,
            "width": _round64(width),
            "height": _round64(height),
            "seed": seed,
        }
        if pid == "placeholder-image":
            params["style"] = style or "gradient"
        body = {"stage": "image2d", "provider_id": pid, "params": params, "inputs": []}
        with httpx.Client(timeout=30) as c:
            r = c.post(f"{base}/api/jobs", json=body)
            r.raise_for_status()
            job = r.json()
            jid = job.get("id") or job.get("job_id")
            if not jid:
                raise RuntimeError(f"no job id from Asset Studio: {job}")
            deadline = time.time() + 240
            result_path = None
            while time.time() < deadline:
                jr = c.get(f"{base}/api/jobs/{jid}")
                jr.raise_for_status()
                js = jr.json()
                st = js.get("status")
                if st == "succeeded":
                    outs = js.get("outputs") or []
                    if outs:
                        result_path = outs[0].get("path")
                    break
                if st in ("failed", "error", "cancelled"):
                    raise RuntimeError(f"Asset Studio job {st}: {js.get('error')}")
                time.sleep(1.5)
            if not result_path:
                raise RuntimeError("Asset Studio job timed out")
        # normalise into requested out_path (handles format conversion)
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        img = Image.open(result_path).convert("RGB")
        img = img.resize((width, height))
        img.save(out_path)
        return ImageResult(path=out_path, provider=f"asset_studio:{pid}",
                           meta={"source": result_path})


class PlaceholderImage(ImageProvider):
    """Offline gradient + soft geometry. Deterministic from prompt+seed."""
    name = "placeholder"
    free = True

    def available(self) -> tuple[bool, str]:
        return True, ""

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        h = abs(hash((prompt, seed))) if seed == -1 else abs(hash((prompt, seed)))
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        # two-tone diagonal gradient palette derived from the prompt hash
        c1 = ((h >> 0) & 0xFF, (h >> 8) & 0xFF, (h >> 16) & 0xFF)
        c2 = ((h >> 5) & 0xFF, (h >> 13) & 0xFF, (h >> 21) & 0xFF)
        # darken for legibility of overlaid captions
        c1 = tuple(int(v * 0.55) for v in c1)
        c2 = tuple(int(v * 0.30) for v in c2)
        img = Image.new("RGB", (width, height), c1)
        top = Image.new("RGB", (width, height), c2)
        mask = Image.new("L", (width, height))
        md = mask.load()
        for y in range(height):
            for x in range(0, width, 4):
                v = int(255 * ((x / width) * 0.6 + (y / height) * 0.4))
                md[x, y] = v
                if x + 1 < width: md[x + 1, y] = v
                if x + 2 < width: md[x + 2, y] = v
                if x + 3 < width: md[x + 3, y] = v
        img = Image.composite(top, img, mask)
        # a few soft translucent blobs for depth
        draw = ImageDraw.Draw(img, "RGBA")
        for i in range(5):
            hh = abs(hash((prompt, seed, i)))
            r = 80 + (hh % 240)
            cx = hh % width
            cy = (hh // 7) % height
            col = (200, (hh >> 4) & 0xFF, (hh >> 8) & 0xFF, 26)
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
        img = img.filter(ImageFilter.GaussianBlur(2))
        img.save(out_path)
        return ImageResult(path=out_path, provider="placeholder", meta={})


class PollinationsImage(ImageProvider):
    """Free, NO-KEY real text-to-image via pollinations.ai (Flux/Turbo).
    Produces genuine images that match the prompt — the recommended default.
    """
    name = "pollinations"
    free = True
    requires_key = None

    def _model(self) -> str:
        return str(settings.get("pollinations_model", "flux"))

    def available(self) -> tuple[bool, str]:
        # public free service — assume reachable; the pipeline falls back on error.
        return True, ""

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        model = self._model()
        s = int(seed) if seed and seed >= 0 else abs(hash(prompt)) % 1_000_000
        url = f"https://image.pollinations.ai/prompt/{quote(prompt[:1600])}"
        params = {"width": int(width), "height": int(height), "seed": s,
                  "nologo": "true", "model": model, "enhance": "true", "safe": "false"}
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        timeout = float(settings.get("pollinations_timeout", 60))
        retries = max(1, int(settings.get("pollinations_retries", 4)))
        last_err: Exception | None = None
        for attempt in range(retries):
            try:
                with httpx.Client(timeout=timeout, follow_redirects=True) as c:
                    r = c.get(url, params=params, headers={"User-Agent": "YT-Automation-Studio/1.0"})
                    # 429 (rate limit) / 5xx are transient — back off and retry rather
                    # than immediately falling back to a gradient placeholder.
                    if r.status_code == 429 or r.status_code >= 500:
                        raise RuntimeError(f"pollinations transient {r.status_code}")
                    r.raise_for_status()
                    data = r.content
                if not data or len(data) < 1200:
                    raise RuntimeError("pollinations returned an empty/invalid image")
                img = Image.open(io.BytesIO(data)).convert("RGB").resize((width, height))
                img.save(out_path)
                return ImageResult(path=out_path, provider=f"pollinations:{model}", meta={"seed": s})
            except Exception as e:  # noqa: BLE001
                last_err = e
                if attempt < retries - 1:
                    time.sleep(min(20.0, 3.0 * (2 ** attempt)))   # 3s, 6s, 12s backoff
        raise RuntimeError(f"pollinations failed after {retries} tries: {last_err}")


_UA = "YT-Automation-Studio/1.0 (+https://example.com; research use)"
# words to strip when turning an AI art-prompt into a real-image SEARCH query
_QSTOP = {
    "cinematic", "dramatic", "lighting", "ultra", "detailed", "high", "contrast", "4k", "8k",
    "hyperrealistic", "photorealistic", "vivid", "saturated", "no", "text", "watermark", "style",
    "render", "octane", "unreal", "engine", "sharp", "focus", "bokeh", "wide", "shot", "aerial",
    "closeup", "close", "up", "of", "a", "an", "the", "with", "and", "in", "on", "epic", "moody",
    "atmospheric", "background", "scene", "view", "image", "photo", "stunning", "beautiful",
}


class _RealImageBase(ImageProvider):
    """Base for providers that fetch REAL photographs by searching a query.
    `realsearch=True` tells the AssetsStage to pass a concise keyword query
    (from the section's b-roll keywords) rather than a cinematic art-prompt."""
    realsearch = True
    free = True

    def _clean_query(self, prompt: str) -> str:
        words = re.findall(r"[A-Za-z][A-Za-z\-']+", prompt.lower())
        out, seen = [], set()
        for w in words:
            if w in _QSTOP or len(w) < 3 or w in seen:
                continue
            seen.add(w)
            out.append(w)
            if len(out) >= 6:
                break
        return " ".join(out) if out else prompt[:60]

    def _download_fit(self, url: str, out_path: str, width: int, height: int) -> None:
        with httpx.Client(timeout=45, follow_redirects=True, headers={"User-Agent": _UA}) as c:
            r = c.get(url)
            r.raise_for_status()
            data = r.content
        if not data or len(data) < 1200:
            raise RuntimeError("empty image")
        img = Image.open(io.BytesIO(data)).convert("RGB")
        img = ImageOps.exif_transpose(img)
        # ── quality gate: reject icons/junk and near-blank (solid colour /
        #    book-cover / near-black) scans so they fall through to the next
        #    source or the AI fallback rather than ruining the video.
        if min(img.size) < 350:
            raise RuntimeError("image too small")
        stat = ImageStat.Stat(img)
        mean = sum(stat.mean) / 3.0
        stddev = sum(stat.stddev) / 3.0
        if stddev < 16:
            raise RuntimeError(f"image too flat/uniform (stddev={stddev:.0f})")
        # ── normalise exposure so dim real photos are actually visible ──
        img = ImageOps.autocontrast(img, cutoff=1)
        if mean < 75:
            img = ImageEnhance.Brightness(img).enhance(min(2.2, 95.0 / max(mean, 22.0)))
            img = ImageEnhance.Contrast(img).enhance(1.05)
        img = ImageOps.fit(img, (width, height), Image.LANCZOS)   # cover-crop to exact frame
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path)


class OpenverseImage(_RealImageBase):
    """Real, commercially-usable CC photos via the Openverse API (free, no key)."""
    name = "openverse"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        q = self._clean_query(prompt)
        params = {"q": q, "page_size": 12, "license_type": "commercial", "mature": "false"}
        with httpx.Client(timeout=30, headers={"User-Agent": _UA}) as c:
            r = c.get("https://api.openverse.org/v1/images/", params=params)
            r.raise_for_status()
            results = r.json().get("results", []) or []
        if not results:
            raise RuntimeError(f"openverse: no results for '{q}'")
        order = list(range(len(results)))
        start = abs(int(seed)) % len(results) if seed and seed >= 0 else 0
        order = order[start:] + order[:start]
        for idx in order:
            item = results[idx]
            url = item.get("url")
            if not url:
                continue
            try:
                self._download_fit(url, out_path, width, height)
                return ImageResult(path=out_path, provider="openverse",
                                   meta={"source": url, "query": q, "title": item.get("title"),
                                         "license": item.get("license"), "creator": item.get("creator"),
                                         "foreign_landing_url": item.get("foreign_landing_url")})
            except Exception:
                continue
        raise RuntimeError(f"openverse: no usable image for '{q}'")


class WikimediaImage(_RealImageBase):
    """Real / public-domain photos via Wikimedia Commons (free, no key).
    Excellent for real places, monuments, history (pyramids, ruins, space)."""
    name = "wikimedia"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        q = self._clean_query(prompt)
        params = {"action": "query", "generator": "search", "gsrsearch": q, "gsrnamespace": 6,
                  "gsrlimit": 12, "prop": "imageinfo", "iiprop": "url|extmetadata",
                  "iiurlwidth": max(int(width), 1280), "format": "json"}
        with httpx.Client(timeout=30, headers={"User-Agent": _UA}) as c:
            r = c.get("https://commons.wikimedia.org/w/api.php", params=params)
            r.raise_for_status()
            pages = list(((r.json().get("query") or {}).get("pages") or {}).values())
        pages.sort(key=lambda p: p.get("index", 999))
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            url = ii.get("thumburl") or ii.get("url")
            if not url or url.lower().rsplit(".", 1)[-1] in ("svg", "pdf", "tif", "tiff", "ogv", "webm"):
                continue
            try:
                self._download_fit(url, out_path, width, height)
                return ImageResult(path=out_path, provider="wikimedia",
                                   meta={"source": url, "query": q, "title": p.get("title")})
            except Exception:
                continue
        raise RuntimeError(f"wikimedia: no usable image for '{q}'")


class PexelsImage(_RealImageBase):
    """Curated real STOCK PHOTOS via Pexels (free key) — the most relevant,
    highest-quality real-photo source. Best for 'real images that fit'."""
    name = "pexels"
    requires_key = "pexels"

    def available(self) -> tuple[bool, str]:
        return (bool(settings.key("pexels")),
                "" if settings.key("pexels") else "Add a free Pexels API key in Settings")

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        key = settings.key("pexels")
        if not key:
            raise RuntimeError("no pexels key")
        q = self._clean_query(prompt)
        orient = "portrait" if height > width else "landscape"
        with httpx.Client(timeout=30, headers={"Authorization": key, "User-Agent": _UA}) as c:
            r = c.get("https://api.pexels.com/v1/search",
                      params={"query": q, "per_page": 15, "orientation": orient})
            r.raise_for_status()
            photos = r.json().get("photos", []) or []
        if not photos:
            raise RuntimeError(f"pexels: no results for '{q}'")
        start = abs(int(seed)) % len(photos) if seed and seed >= 0 else 0
        for idx in list(range(len(photos)))[start:] + list(range(len(photos)))[:start]:
            src = photos[idx].get("src") or {}
            url = src.get("large2x") or src.get("large") or src.get("original")
            if not url:
                continue
            try:
                self._download_fit(url, out_path, width, height)
                return ImageResult(path=out_path, provider="pexels",
                                   meta={"source": photos[idx].get("url"), "query": q,
                                         "photographer": photos[idx].get("photographer")})
            except Exception:
                continue
        raise RuntimeError(f"pexels: no usable image for '{q}'")


class PixabayImage(_RealImageBase):
    """Real stock photos via Pixabay (free key)."""
    name = "pixabay"
    requires_key = "pixabay"

    def available(self) -> tuple[bool, str]:
        return (bool(settings.key("pixabay")),
                "" if settings.key("pixabay") else "Add a free Pixabay API key in Settings")

    def generate(self, prompt: str, out_path: str, *, width: int = 1280, height: int = 720,
                 style: str | None = None, seed: int = -1) -> ImageResult:
        key = settings.key("pixabay")
        if not key:
            raise RuntimeError("no pixabay key")
        q = self._clean_query(prompt)
        orient = "vertical" if height > width else "horizontal"
        with httpx.Client(timeout=30, headers={"User-Agent": _UA}) as c:
            r = c.get("https://pixabay.com/api/",
                      params={"key": key, "q": q, "image_type": "photo", "orientation": orient,
                              "per_page": 20, "safesearch": "true"})
            r.raise_for_status()
            hits = r.json().get("hits", []) or []
        if not hits:
            raise RuntimeError(f"pixabay: no results for '{q}'")
        start = abs(int(seed)) % len(hits) if seed and seed >= 0 else 0
        for idx in list(range(len(hits)))[start:] + list(range(len(hits)))[:start]:
            url = hits[idx].get("largeImageURL") or hits[idx].get("webformatURL")
            if not url:
                continue
            try:
                self._download_fit(url, out_path, width, height)
                return ImageResult(path=out_path, provider="pixabay",
                                   meta={"source": hits[idx].get("pageURL"), "query": q})
            except Exception:
                continue
        raise RuntimeError(f"pixabay: no usable image for '{q}'")


# selection order honours settings['image_priority']. Real-photo channels use:
#   pexels/pixabay (keyed, best) -> openverse -> wikimedia -> pollinations (AI) -> placeholder
register(PollinationsImage())
register(PexelsImage())
register(PixabayImage())
register(OpenverseImage())
register(WikimediaImage())
register(AssetStudioImage())
register(PlaceholderImage())
