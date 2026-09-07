"""Stock photo providers — optional b-roll imagery from free stock APIs.

These are *optional* enrichment sources. The pipeline never depends on them:
every section already gets a generated image from the `image` capability. When a
stock key is configured we additionally fetch a real photograph matching the
section's b-roll keywords, which can lend authenticity to certain scenes.

Two backends are registered:
  * PexelsStock   (https://api.pexels.com/v1/search) — key in `Authorization` header.
  * PixabayStock  (https://pixabay.com/api/)          — key as a query parameter.

Both are robust: any network/HTTP/parse error returns None instead of raising,
so a flaky stock service can never break image production.
"""
from __future__ import annotations

from pathlib import Path

import httpx

from ..config import settings
from .base import ImageResult, StockProvider, pick, register

# Generous-but-bounded timeouts so a slow stock API never stalls the pipeline.
_TIMEOUT = httpx.Timeout(15.0, connect=8.0)
# Pretend to be a normal client; some CDNs reject blank user agents.
_HEADERS = {"User-Agent": "YouTubeAutomationStudio/1.0 (+local)"}


def _download(url: str, out_path: str, *, headers: dict | None = None) -> bool:
    """Stream a remote image to disk. Returns True on success, else False."""
    try:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", url, timeout=_TIMEOUT,
                          headers={**_HEADERS, **(headers or {})},
                          follow_redirects=True) as r:
            r.raise_for_status()
            with open(out_path, "wb") as fh:
                for chunk in r.iter_bytes(chunk_size=65536):
                    if chunk:
                        fh.write(chunk)
        # sanity check: a non-empty file actually landed
        return Path(out_path).exists() and Path(out_path).stat().st_size > 0
    except Exception:
        return False


# ── Pexels ───────────────────────────────────────────────────────────────
class PexelsStock(StockProvider):
    """Pexels photo search. Free API key required (header auth)."""
    name = "pexels"
    free = True
    requires_key = "pexels"

    _ENDPOINT = "https://api.pexels.com/v1/search"

    def available(self) -> tuple[bool, str]:
        if settings.key("pexels"):
            return True, ""
        return False, "no Pexels API key configured"

    def search_image(self, query: str, out_path: str, *,
                     orientation: str = "landscape") -> ImageResult | None:
        key = settings.key("pexels")
        if not key:
            return None
        # Pexels accepts landscape | portrait | square.
        orient = orientation if orientation in ("landscape", "portrait", "square") else "landscape"
        params = {
            "query": query,
            "orientation": orient,
            "per_page": 5,            # grab a few so we can skip empties
            "size": "large",
        }
        try:
            r = httpx.get(self._ENDPOINT, params=params,
                          headers={**_HEADERS, "Authorization": key},
                          timeout=_TIMEOUT)
            r.raise_for_status()
            data = r.json()
        except Exception:
            return None

        photos = (data or {}).get("photos") or []
        for photo in photos:
            src = photo.get("src") or {}
            # Prefer a high-quality but not absurdly huge variant.
            url = (src.get("large2x") or src.get("large")
                   or src.get("original") or src.get("medium"))
            if not url:
                continue
            if _download(url, out_path):
                return ImageResult(
                    path=out_path,
                    provider="pexels",
                    meta={
                        "query": query,
                        "photographer": photo.get("photographer"),
                        "source_url": photo.get("url"),
                        "id": photo.get("id"),
                    },
                )
        return None


# ── Pixabay ──────────────────────────────────────────────────────────────
class PixabayStock(StockProvider):
    """Pixabay photo search. Free API key required (query-param auth)."""
    name = "pixabay"
    free = True
    requires_key = "pixabay"

    _ENDPOINT = "https://pixabay.com/api/"

    def available(self) -> tuple[bool, str]:
        if settings.key("pixabay"):
            return True, ""
        return False, "no Pixabay API key configured"

    def search_image(self, query: str, out_path: str, *,
                     orientation: str = "landscape") -> ImageResult | None:
        key = settings.key("pixabay")
        if not key:
            return None
        # Pixabay orientation values: "horizontal" | "vertical" | "all".
        if orientation == "portrait":
            orient = "vertical"
        elif orientation == "landscape":
            orient = "horizontal"
        else:
            orient = "all"
        params = {
            "key": key,
            "q": query,
            "image_type": "photo",
            "orientation": orient,
            "per_page": 5,
            "safesearch": "true",
            "order": "popular",
        }
        try:
            r = httpx.get(self._ENDPOINT, params=params,
                          headers=_HEADERS, timeout=_TIMEOUT)
            r.raise_for_status()
            data = r.json()
        except Exception:
            return None

        hits = (data or {}).get("hits") or []
        for hit in hits:
            # largeImageURL is a hefty render; fullHDURL/imageURL need higher tiers.
            url = (hit.get("largeImageURL") or hit.get("fullHDURL")
                   or hit.get("webformatURL"))
            if not url:
                continue
            if _download(url, out_path):
                return ImageResult(
                    path=out_path,
                    provider="pixabay",
                    meta={
                        "query": query,
                        "user": hit.get("user"),
                        "source_url": hit.get("pageURL"),
                        "id": hit.get("id"),
                    },
                )
        return None


# ── module helper ──────────────────────────────────────────────────────────
def search_image(query: str, out_path: str, **kw) -> ImageResult | None:
    """Convenience: search via the best available stock provider.

    Honours an optional `stock_priority` setting, falling back to registry
    order. Returns None when no stock provider is available or the search
    yields nothing — callers should treat stock imagery as best-effort.
    """
    provider = pick("stock", settings.get("stock_priority"))
    if provider is None:
        return None
    try:
        return provider.search_image(query, out_path, **kw)
    except Exception:
        return None


# Register both providers (selection still honours availability / priority).
register(PexelsStock())
register(PixabayStock())
