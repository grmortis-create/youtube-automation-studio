"""ThumbnailStage — generate high-CTR thumbnails with A/B variants.

Approach (per the viral playbook): a vivid, high-contrast generated base image
+ a large punchy <=4-word overlay in a heavy outlined font (Impact-style),
with a colour accent and a darkened band for legibility on mobile.

We now produce THREE distinct variants per video so the UI can A/B test:
each variant varies the base-image seed/source AND the text treatment
(accent colour + layout: bottom-left band, centred drama, or top kicker).
Variant 1 is the default (Video.thumbnail_path); all three are stored in
Video.meta["thumbnail_variants"] and recorded as Assets with meta={"variant":n}.

Marks the video READY (the upload-ready milestone). Never fails the video —
falls back to a single variant if generation of the others errors out.
"""
from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from ..config import THUMBS_DIR, settings
from ..db import session_scope
from ..models import Asset, Video, VideoStatus
from ..providers.base import pick
from ..providers.image import PlaceholderImage
from .base import PipelineContext, Stage

_FONT_CANDIDATES = [
    "C:/Windows/Fonts/impact.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/Arialbd.ttf",
    "arialbd.ttf",
    "arial.ttf",
]
_ACCENTS = [(255, 209, 0), (255, 59, 48), (10, 200, 120), (0, 174, 255), (175, 82, 222)]

# Three distinct A/B treatments. Each varies the accent colour, the text layout
# (where the headline sits) and the base-image seed offset so the variants look
# genuinely different rather than the same picture recoloured.
#   layout:
#     "bottom"  — classic high-CTR lower band, left-aligned (the proven default)
#     "center"  — big centred drama with a full-width scrim
#     "top"     — kicker bar up top, headline beneath, bottom kept clean
_VARIANTS = [
    {"layout": "bottom", "accent": (255, 209, 0), "seed_offset": 0, "contrast": 1.12, "color": 1.18},
    {"layout": "center", "accent": (255, 59, 48), "seed_offset": 101, "contrast": 1.20, "color": 1.10},
    {"layout": "top", "accent": (0, 174, 255), "seed_offset": 202, "contrast": 1.08, "color": 1.28},
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _thumb_text(video: Video) -> str:
    txt = (video.meta or {}).get("thumbnail_text") or ""
    if not txt:
        # derive a punchy <=4 word phrase from the title
        words = [w for w in (video.title or video.topic or "WATCH THIS").split() if w]
        txt = " ".join(words[:4])
    return txt.upper()[:48]


def _fit_lines(draw: ImageDraw.ImageDraw, text: str, safe_w: int, max_h: int,
               *, start_size: int = 150, min_size: int = 48) -> tuple[ImageFont.FreeTypeFont, list[str], int]:
    """Shrink the font until the (<=2-line) headline fits the safe box."""
    size = start_size
    lines: list[str] = [text]
    while size > min_size:
        font = _font(size)
        wrap_at = max(6, int(safe_w / (size * 0.52)))
        lines = textwrap.wrap(text, width=wrap_at) or [text]
        lines = lines[:2]
        widest = max(draw.textlength(ln, font=font) for ln in lines)
        line_h = size * 1.06
        if widest <= safe_w and line_h * len(lines) <= max_h:
            break
        size -= 6
    return _font(size), lines, size


class ThumbnailStage(Stage):
    name = "thumbnail"
    weight = 0.6

    async def run(self, ctx: PipelineContext) -> None:
        await asyncio.to_thread(self._make, ctx)

    # ── base image -------------------------------------------------------
    def _make_base(self, ctx: PipelineContext, prompt: str, dest: str,
                   *, W: int, H: int, seed: int) -> None:
        """Render a vivid base image into `dest`, never raising."""
        provider = pick("image", settings.get("image_priority")) or PlaceholderImage()
        try:
            provider.generate(prompt, dest, width=W, height=H, style="gradient", seed=seed)
        except Exception as e:  # never fail the whole video for a thumbnail
            ctx.emit(level="warn", stage=self.name,
                     message=f"image gen failed ({e}); using placeholder")
            PlaceholderImage().generate(prompt, dest, width=W, height=H, seed=seed)

    # ── one styled variant ----------------------------------------------
    def _compose(self, base_path: str, out_path: str, text: str, spec: dict,
                 *, W: int, H: int) -> None:
        """Compose one finished thumbnail from a base image + a text treatment."""
        img = Image.open(base_path).convert("RGB").resize((W, H))
        img = ImageEnhance.Contrast(img).enhance(spec.get("contrast", 1.12))
        img = ImageEnhance.Color(img).enhance(spec.get("color", 1.18))
        img = img.convert("RGBA")

        layout = spec["layout"]
        accent = spec["accent"]
        safe_w = int(W * 0.92)

        # ── legibility scrim varies by layout ──
        shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shade)
        if layout == "center":
            # full, even darkening so big centred text pops
            for y in range(H):
                a = int(90 + 70 * abs((y / H) - 0.5) * 2)
                sd.line([(0, y), (W, y)], fill=(0, 0, 0, min(190, a)))
        elif layout == "top":
            for y in range(H):
                a = int(170 * max(0.0, (H * 0.40 - y) / (H * 0.40)))
                sd.line([(0, y), (W, y)], fill=(0, 0, 0, a))
        else:  # bottom (default)
            for y in range(H):
                a = int(150 * max(0, (y - H * 0.45) / (H * 0.55)))
                sd.line([(0, y), (W, y)], fill=(0, 0, 0, a))
        img = Image.alpha_composite(img, shade).convert("RGB")
        draw = ImageDraw.Draw(img, "RGBA")

        if layout == "center":
            max_h = int(H * 0.6)
            font, lines, size = _fit_lines(draw, text, safe_w, max_h, start_size=164)
            line_h = int(size * 1.06)
            total_h = line_h * len(lines)
            y = int(H * 0.5 - total_h / 2)
            # centred accent underline
            uw = int(safe_w * 0.40)
            draw.rectangle([(W - uw) // 2, y - 22, (W + uw) // 2, y - 10], fill=accent)
            for ln in lines:
                tw = draw.textlength(ln, font=font)
                x = int((W - tw) / 2)
                draw.text((x, y), ln, font=font, fill=(255, 255, 255),
                          stroke_width=max(5, size // 14), stroke_fill=(0, 0, 0))
                y += line_h
        elif layout == "top":
            max_h = int(H * 0.42)
            font, lines, size = _fit_lines(draw, text, safe_w, max_h, start_size=132)
            x = int(W * 0.04)
            y = int(H * 0.06)
            # bold kicker bar above the headline
            draw.rectangle([x, y, x + int(safe_w * 0.45), y + 16], fill=accent)
            y += 30
            line_h = int(size * 1.06)
            for ln in lines:
                draw.text((x, y), ln, font=font, fill=(255, 255, 255),
                          stroke_width=max(4, size // 16), stroke_fill=(0, 0, 0))
                y += line_h
        else:  # bottom (the proven default)
            max_h = int(H * 0.5)
            font, lines, size = _fit_lines(draw, text, safe_w, max_h, start_size=150)
            line_h = int(size * 1.06)
            total_h = line_h * len(lines)
            y = int(H * 0.92 - total_h)
            x = int(W * 0.04)
            draw.rectangle([x, y - 18, x + int(safe_w * 0.34), y - 6], fill=accent)
            for ln in lines:
                draw.text((x, y), ln, font=font, fill=(255, 255, 255),
                          stroke_width=max(4, size // 16), stroke_fill=(0, 0, 0))
                y += line_h

        img.save(out_path, quality=90)

    def _make(self, ctx: PipelineContext) -> None:
        W, H = 1280, 720
        wd = ctx.stage_dir("thumbnail")
        vid = ctx.video.id or 1

        prompt = (ctx.video.meta or {}).get("thumbnail_prompt") or (
            f"{ctx.video.topic}, {ctx.channel.visual_style if ctx.channel else 'cinematic'}, "
            f"dramatic lighting, ultra high contrast, vivid saturated colors, single bold focal subject, "
            f"cinematic, eye-catching, 4k")
        text = _thumb_text(ctx.video)

        variants: list[dict] = []        # [{path, variant, accent}]
        for n, spec in enumerate(_VARIANTS, start=1):
            out = str(THUMBS_DIR / f"video_{vid}_v{n}.jpg")
            try:
                base = str(wd / f"base_v{n}.png")
                self._make_base(ctx, prompt, base, W=W, H=H,
                                seed=vid * 1000 + spec["seed_offset"])
                self._compose(base, out, text, spec, W=W, H=H)
                variants.append({"path": out, "variant": n, "accent": list(spec["accent"]),
                                 "layout": spec["layout"]})
            except Exception as e:  # a bad variant must never sink the rest
                ctx.emit(level="warn", stage=self.name,
                         message=f"thumbnail variant {n} failed ({e}); skipping")

        # Absolute fallback: if every variant somehow failed, force one plain
        # placeholder-based thumbnail so the video still has an image.
        if not variants:
            out = str(THUMBS_DIR / f"video_{vid}_v1.jpg")
            base = str(wd / "base_v1.png")
            PlaceholderImage().generate(prompt, base, width=W, height=H, seed=vid)
            self._compose(base, out, text, _VARIANTS[0], W=W, H=H)
            variants.append({"path": out, "variant": 1, "accent": list(_VARIANTS[0]["accent"]),
                             "layout": _VARIANTS[0]["layout"]})

        default_path = variants[0]["path"]

        with session_scope() as s:
            v = s.get(Video, ctx.video.id)
            v.thumbnail_path = default_path
            meta = dict(v.meta or {})
            # rich record (path + accent + layout) so the UI can show all three
            meta["thumbnail_variants"] = [
                {"path": vv["path"], "variant": vv["variant"],
                 "accent": vv["accent"], "layout": vv["layout"]}
                for vv in variants
            ]
            v.meta = meta
            if v.status == VideoStatus.ASSEMBLED:
                v.status = VideoStatus.READY
            s.add(v)
            for vv in variants:
                s.add(Asset(video_id=v.id, kind="thumbnail", path=vv["path"], provider="thumbnail",
                            prompt=prompt,
                            meta={"text": text, "variant": vv["variant"],
                                  "layout": vv["layout"], "accent": vv["accent"]}))

        ctx.data["thumbnail_path"] = default_path
        ctx.data["thumbnail_variants"] = [vv["path"] for vv in variants]
        ctx.emit(level="success", stage=self.name,
                 message=f"{len(variants)} thumbnail variant(s) ready → {Path(default_path).name}",
                 data={"path": default_path, "text": text,
                       "variants": [vv["path"] for vv in variants]})
