"""AssetsStage — generate one cinematic still per script section.

Runs after Voice. For every entry in ctx.data["sections"] it produces a PNG sized
to the video's target resolution and stores it under ASSETS_DIR/video_<id>/ as
sec_<i>.png, recording an Asset row. The primary backend is whatever the
`image` capability selects (Asset Studio first); if that errors for any reason we
fall back to the always-available "placeholder" provider so a section *always*
ends up with an image (the Assemble stage depends on section["image"]).

Optionally, when a stock provider (Pexels/Pixabay) is configured and the section
carries b-roll keywords, we also fetch one real photograph into section["broll"]
for downstream enrichment. Stock fetching is strictly best-effort and never
fails the stage.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import re

from ..config import ASSETS_DIR, settings
from ..db import session_scope
from ..models import Asset, Channel
from ..providers import stock as stock_mod
from ..providers import video as _video
from ..providers import ai_video as _ai_video
from ..providers import image_consistent as _consistent
from ..providers.base import _by_name, pick
from ..providers.image import PlaceholderImage
from ..services import ffmpeg, news
from .base import PipelineContext, Stage

_QSTOP = {"cinematic", "dramatic", "lighting", "ultra", "detailed", "the", "and", "with",
          "of", "a", "an", "no", "text", "watermark", "style", "scene", "view", "shocking", "shock",
          "open", "opening", "frame", "subtle", "detail", "collapse", "montage", "loop", "cta", "close",
          "wide", "aerial", "epic", "moody", "atmospheric", "background", "image", "photo", "establishing",
          "interior", "exterior", "footage", "clip", "first", "final"}
# Filler words stripped from the TOPIC when deriving the on-screen subject anchor.
_TOPIC_STOP = {"what", "if", "really", "the", "of", "a", "an", "in", "on", "is", "are", "could", "would",
               "will", "do", "does", "you", "your", "why", "how", "when", "that", "this", "into", "for",
               "and", "or", "to", "at", "lives", "live", "happens", "happen", "parts", "part", "things",
               "thing", "people", "one", "actually", "ever", "never", "every", "most", "deepest", "really",
               "where", "which", "when", "who", "appears", "appear", "only", "once", "about", "into",
               "some", "many", "still", "hums", "sleeps", "lifetime", "secret", "secrets"}


def _target_resolution(fmt: str) -> tuple[int, int]:
    """Pick the canvas size for the video's format."""
    if fmt == "short":
        w, h = settings.get("short_resolution", [1080, 1920])
    else:
        w, h = settings.get("long_resolution", [1920, 1080])
    return int(w), int(h)


def _section_seed(video_id: int, index: int) -> int:
    """Deterministic, per-section seed so re-runs reproduce the same imagery."""
    return (int(video_id or 0) * 1000 + index) & 0x7FFFFFFF


def _topic_anchor(topic: str) -> str:
    """The core on-screen SUBJECT of the video, e.g. 'ocean' from 'What Really
    Lives in the Deepest Parts of the Ocean?'. Every image is anchored to this so
    the visuals always match the topic — even when a section's keywords are weak."""
    words = [w for w in re.findall(r"[a-z][a-z'\-]+", (topic or "").lower())
             if len(w) > 3 and w not in _TOPIC_STOP]
    # the subject is usually the FIRST content words (e.g. 'town sky', 'lost city', 'ocean')
    return " ".join(words[:2]) if words else (topic or "").strip()


def _img_query(anchor: str, sec: dict, k: int = 0) -> str:
    """Topic-anchored image query + a concrete (non-generic) descriptor for variety,
    drawn from the section's keywords / visual prompt."""
    cand = []
    for src in (sec.get("broll_keywords") or []):
        for w in re.findall(r"[a-z][a-z'\-]+", str(src).lower()):
            if len(w) > 3 and w not in _QSTOP and w not in _TOPIC_STOP:
                cand.append(w)
    if not cand:
        base = (sec.get("visual_prompt") or sec.get("heading") or "").lower()
        cand = [w for w in re.findall(r"[a-z][a-z'\-]+", base)
                if len(w) > 3 and w not in _QSTOP and w not in _TOPIC_STOP]
    desc = cand[k % len(cand)] if cand else ""
    q = (anchor + " " + desc).strip()
    return q or anchor or (sec.get("heading") or "documentary")


class AssetsStage(Stage):
    name = "assets"
    weight = 1.6

    async def run(self, ctx: PipelineContext) -> None:
        sections = ctx.data.get("sections") or []
        if not sections:
            ctx.emit(level="warn", stage=self.name,
                     message="no sections in ctx.data['sections']; nothing to illustrate")
            return

        fmt = ctx.video.fmt or "long"
        width, height = _target_resolution(fmt)
        orientation = "portrait" if fmt == "short" else "landscape"
        video_id = ctx.video.id
        out_dir = ASSETS_DIR / f"video_{video_id}"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Per-channel / per-video image source order (real-photo channels can put
        # "openverse"/"wikimedia" first); falls back to the global default.
        priority = (ctx.video.meta or {}).get("image_priority")
        if not priority and ctx.channel and ctx.channel.settings:
            priority = ctx.channel.settings.get("image_priority")
        if not priority:
            priority = settings.get("image_priority")

        # Authored videos: a Claude-written script where each section carries an
        # explicit "visual" spec — the highest-fidelity "show the source" path:
        # a real benchmark chart (fit + gentle zoom) or a screenshot of the actual
        # page we're covering, scrolled top→bottom, matched to the narration length.
        if any(isinstance(s.get("visual"), dict) for s in sections):
            await self._illustrate_authored(ctx, sections, width, height, out_dir, video_id)
            return

        # Kids-song channels: one bright cartoon still per scene (AI-first), each
        # optionally animated into REAL motion via the ai_video provider.
        if bool(ctx.data.get("is_song") or (ctx.channel and getattr(ctx.channel, "kind", "") == "kids_song")):
            await self._illustrate_kids(ctx, sections, width, height, out_dir,
                                        priority or ["pollinations", "placeholder"], video_id)
            return

        # AI/tech NEWS channels: real article images (og:image) + AI/stock concept shots.
        if ctx.channel and getattr(ctx.channel, "kind", "") == "news":
            await self._illustrate_news(ctx, sections, width, height, out_dir,
                                        priority or ["pexels", "pollinations", "placeholder"], video_id)
            return

        # Visual density: generate MULTIPLE images per section so the picture
        # changes every ~15-20s (retention) and tracks the script. Count per
        # section is proportional to its narration length.
        spi = float(settings.get("short_seconds_per_image", 3) if fmt == "short"
                    else settings.get("long_seconds_per_image", 17))
        max_per = int(settings.get("max_images_per_section", 5))
        max_total = int(settings.get("max_images_total", 44))
        durs = [max(0.6, float(s.get("duration", 0)) or 0.0) for s in sections]
        total_dur = sum(durs) or float(len(sections))
        target = min(max_total, max(len(sections), round(total_dur / spi)))
        counts = [max(1, min(max_per, round(target * d / total_dur))) for d in durs]
        planned = sum(counts)

        ctx.emit(level="info", stage=self.name,
                 message=f"Illustrating {len(sections)} scenes → {planned} images @ {width}x{height} "
                         f"(~1 every {total_dur / max(planned, 1):.0f}s); source: {', '.join(priority)}")

        anchor = _topic_anchor(ctx.video.topic or ctx.video.title or "")
        # Real-motion video b-roll (per-channel or global toggle) — only if a stock
        # video key is present.
        video_broll = bool((ctx.video.meta or {}).get("video_broll")
                           or (ctx.channel.settings.get("video_broll") if ctx.channel else False)
                           or settings.get("video_broll", False)) and _video.available()
        done = 0
        for i, sec in enumerate(sections):
            if ctx.cancelled():
                ctx.emit(level="warn", stage=self.name, message="cancelled — stopping asset generation")
                return
            ai_prompt = (
                f"{sec.get('visual_prompt') or sec.get('heading') or ctx.video.topic}, "
                f"{ctx.channel.visual_style if ctx.channel else 'cinematic'}, cinematic, dramatic lighting, "
                f"ultra detailed, no text, no watermark"
            )
            images: list[str] = []
            for k in range(counts[i]):
                # every image is anchored to the video's SUBJECT + a varied descriptor,
                # so the visuals always match the topic (even with weak section keywords).
                query = _img_query(anchor, sec, k)
                seed = _section_seed(video_id, i) + k * 7
                out_path = str(out_dir / f"sec_{i:02d}_{k}.png")
                result = await asyncio.to_thread(
                    self._generate_image, ai_prompt, query, out_path, width, height, seed, ctx, i, priority)
                images.append(result["path"])
                with session_scope() as s:
                    s.add(Asset(video_id=video_id, kind="image", path=result["path"],
                                prompt=(query if result.get("real") else ai_prompt),
                                provider=result["provider"],
                                meta={"section": i, "img": k, "width": width, "height": height,
                                      "seed": seed, "real": result.get("real", False),
                                      "source": result.get("source")}))
                done += 1
                ctx.emit(level="info", stage=self.name,
                         message=f"image {done}/{planned} (scene {i + 1}, '{query[:24]}') via {result['provider']}",
                         data={"section": i, "image": result["path"]},
                         progress=done / max(planned, 1))
            sec["images"] = images
            sec["image"] = images[0] if images else None

            # optional real-motion video b-roll clip for this scene
            if video_broll:
                clip_q = _img_query(anchor, sec, 0)
                clip_path = str(out_dir / f"sec_{i:02d}_clip.mp4")
                cp = await asyncio.to_thread(_video.search_clip, clip_q, clip_path,
                                             width=width, height=height, seed=_section_seed(video_id, i))
                if cp:
                    sec["clip"] = cp
                    with session_scope() as s:
                        s.add(Asset(video_id=video_id, kind="clip", path=cp, prompt=clip_q,
                                    provider="stock-video", meta={"section": i}))
                    ctx.emit(level="info", stage=self.name,
                             message=f"scene {i + 1}: 🎬 real video b-roll '{clip_q[:24]}'")

        ctx.emit(level="success", stage=self.name,
                 message=f"Generated {done} images across {len(sections)} scenes"
                         + (" + video b-roll" if video_broll else ""),
                 data={"dir": str(out_dir)})

    # ── kids-song illustration (cartoon stills + optional AI animation) ──
    async def _illustrate_kids(self, ctx: PipelineContext, sections: list[dict], width: int,
                               height: int, out_dir: Path, priority, video_id: int) -> None:
        animate_ok = _ai_video.available()
        clip_secs = float(settings.get("ai_video_seconds_per_clip", 5))
        max_secs = float(settings.get("ai_video_max_seconds", 60))
        used = 0.0
        n = len(sections)
        # Character-consistency layer: lock the channel's cast (Nano Banana) so the
        # SAME characters appear in every scene — and in every future episode.
        char_ref = await asyncio.to_thread(self._ensure_character_sheet, ctx, out_dir)
        use_consistent = _consistent.available() and bool(char_ref)
        src = "Nano Banana (consistent cast)" if use_consistent else ", ".join(priority)
        if animate_ok:
            est = _ai_video.estimate_cost(min(max_secs, n * clip_secs))
            ctx.emit(level="info", stage=self.name,
                     message=f"Animating {n} cartoon scenes via AI video (≤{int(max_secs)}s, ~${est:.2f}); "
                             f"stills: {src}")
        else:
            ctx.emit(level="info", stage=self.name,
                     message=f"Illustrating {n} cartoon scenes @ {width}x{height} with Ken-Burns motion "
                             f"(add a fal key for real AI animation); stills: {src}")

        for i, sec in enumerate(sections):
            if ctx.cancelled():
                ctx.emit(level="warn", stage=self.name, message="cancelled — stopping illustration")
                return
            prompt = sec.get("visual_prompt") or sec.get("heading") or ctx.video.topic
            still = str(out_dir / f"sec_{i:02d}.png")
            seed = _section_seed(video_id, i)
            path, provider_name = None, ""
            # 1) character-locked render (Nano Banana + the channel cast sheet)
            if use_consistent:
                cp = await asyncio.to_thread(_consistent.generate, prompt, still,
                                             width=width, height=height, seed=seed, refs=[char_ref])
                if cp and Path(cp).exists():
                    path, provider_name = cp, "nano-banana"
            # 2) fallback: the normal AI-image cascade (Flux/Pollinations → placeholder)
            if path is None:
                result = await asyncio.to_thread(self._generate_image, prompt, prompt, still,
                                                 width, height, seed, ctx, i, priority)
                path, provider_name = result["path"], result["provider"]
            sec["images"] = [path]
            sec["image"] = path
            with session_scope() as s:
                s.add(Asset(video_id=video_id, kind="image", path=path, prompt=prompt,
                            provider=provider_name,
                            meta={"section": i, "kids": True, "consistent": provider_name == "nano-banana",
                                  "width": width, "height": height, "seed": seed}))

            # animate the scene into real motion if a video key is set + budget remains
            if animate_ok and used + clip_secs <= max_secs:
                clip = str(out_dir / f"sec_{i:02d}_clip.mp4")
                motion = (f"{prompt}. Gentle playful cartoon motion: the character waves, bounces "
                          f"and smiles, soft camera push-in, smooth, seamless loop")
                cp, anim = None, "ai-video"
                # all-in-one: Vidu Reference-to-Video keeps the LOCKED cast consistent + moving
                if char_ref and _ai_video.reference_available():
                    cp = await asyncio.to_thread(_ai_video.reference_to_video, [char_ref], clip,
                                                 prompt=motion, duration=clip_secs, seed=seed,
                                                 size=(width, height))
                    if cp:
                        anim = "vidu-reference"
                if cp is None:
                    cp = await asyncio.to_thread(_ai_video.animate, path, clip, prompt=motion,
                                                 duration=clip_secs, seed=seed, size=(width, height))
                if cp:
                    sec["clip"] = cp
                    sec["images"] = []          # clip-only scene (assemble uses the motion clip)
                    used += clip_secs
                    with session_scope() as s:
                        s.add(Asset(video_id=video_id, kind="clip", path=cp, prompt=motion,
                                    provider=anim, meta={"section": i, "seconds": clip_secs}))
                    ctx.emit(level="info", stage=self.name,
                             message=f"scene {i + 1}: 🎬 {anim} ({used:.0f}/{int(max_secs)}s)")

            ctx.emit(level="info", stage=self.name,
                     message=f"scene {i + 1}/{n} illustrated via {provider_name}",
                     data={"section": i, "image": path}, progress=(i + 1) / float(n))

        spent = _ai_video.estimate_cost(used) if used else 0.0
        ctx.emit(level="success", stage=self.name,
                 message=f"Illustrated {n} cartoon scenes"
                         + (" · consistent cast" if use_consistent else "")
                         + (f" · {used:.0f}s AI animation (~${spent:.2f})" if used else " · Ken-Burns motion"),
                 data={"dir": str(out_dir), "animated_seconds": used})

    def _ensure_character_sheet(self, ctx: PipelineContext, out_dir: Path) -> str | None:
        """Create (once) a reusable cast 'model sheet' for the channel and persist its
        path on the channel, so EVERY future episode renders the SAME characters.
        Returns the sheet path, or None when Nano Banana isn't configured."""
        if not _consistent.available():
            return None
        ch = ctx.channel
        cur = (getattr(ch, "settings", None) or {}).get("character_ref") if ch else None
        if cur and Path(cur).exists():
            return cur
        from ..services import lyrics
        cast = lyrics.character_sheet(ch)
        sheet_prompt = (f"Character model sheet for a children's cartoon: {cast}. "
                        f"Full-body line-up, several happy poses and expressions, front and side views, "
                        f"clean flat pastel background, consistent character design, no text.")
        sheet_path = (str(ASSETS_DIR / f"channel_{ch.id}_cast.png")
                      if (ch and ch.id) else str(out_dir / "cast.png"))
        cp = None
        if _consistent.available():
            cp = _consistent.generate(sheet_prompt, sheet_path, seed=777, refs=None)
        if not cp:
            # FREE anchor: one consistent reference via the normal image cascade (Flux),
            # so Vidu Reference-to-Video has a cast to lock onto without paid Nano Banana.
            try:
                res = self._generate_image(sheet_prompt, sheet_prompt, sheet_path,
                                           1024, 1024, 777, ctx, -1, ["pollinations", "placeholder"])
                cp = res.get("path") if isinstance(res, dict) else None
            except Exception:  # noqa: BLE001
                cp = None
        if not cp or not Path(cp).exists():
            return None
        if ch and ch.id:
            with session_scope() as s:
                c = s.get(Channel, ch.id)
                if c is not None:
                    d = dict(c.settings or {})
                    d["character_ref"] = cp
                    c.settings = d
                    s.add(c)
            ctx.emit(level="success", stage=self.name,
                     message="🎨 created the channel cast sheet — characters stay identical across every episode.")
        return cp

    # ── live AI-news illustration (real article images + AI/stock concept) ──
    async def _illustrate_news(self, ctx: PipelineContext, sections: list[dict], width: int,
                               height: int, out_dir: Path, priority, video_id: int) -> None:
        n = len(sections)
        conc = max(1, int(settings.get("image_concurrency", 2)))
        sem = asyncio.Semaphore(conc)
        # generated (Flux) FIRST, then REAL stock photos as fallback, placeholder only
        # if literally everything fails — so the gradient "circles" essentially never appear.
        ai_priority = ["pollinations", "pexels", "openverse", "wikimedia", "placeholder"]
        ctx.emit(level="info", stage=self.name,
                 message=f"Illustrating {n} stories in PARALLEL (real source images first, AI fill)…")

        def _shots(sec):
            sh = [str(x).strip() for x in (sec.get("shots") or []) if str(x).strip()]
            if not sh:
                ent = sec.get("entity") or ""
                sh = [f"{ent} {k}".strip() for k in (sec.get("broll_keywords") or [ent or "technology"])] \
                    or [ent or "artificial intelligence"]
            return sh

        def _target(sec):
            return max(2, min(3, int(round((float(sec.get("duration", 0.0)) or 7.0) / 9.0))))

        # 1) REAL images for every story, fetched CONCURRENTLY (bounded)
        async def fetch_real(i, sec):
            urls = sec.get("news_urls") or ([sec.get("news_url")] if sec.get("news_url") else [])
            if not urls:
                return i, []
            async with sem:
                try:
                    return i, await asyncio.to_thread(news.best_images, urls,
                                                      str(out_dir / f"sec_{i:02d}_real"), _target(sec), 300)
                except Exception:  # noqa: BLE001
                    return i, []
        reals = dict(await asyncio.gather(*[fetch_real(i, s) for i, s in enumerate(sections)]))

        # 2) AI fill for the remaining beats, all generated CONCURRENTLY (bounded)
        async def gen_ai(i, j, shot, seed):
            prompt = (f"{shot}. Photorealistic editorial tech-news illustration, "
                      f"{ctx.channel.visual_style if ctx.channel else 'sleek futuristic, high contrast'}, "
                      f"sharp focus, ultra detailed, no text, no watermark")
            async with sem:
                res = await asyncio.to_thread(self._generate_image, prompt, shot,
                                              str(out_dir / f"sec_{i:02d}_ai{j}.png"),
                                              width, height, seed, ctx, i, ai_priority)
            return i, (res.get("path") if isinstance(res, dict) else None)
        tasks = []
        for i, sec in enumerate(sections):
            sh = _shots(sec)
            for j in range(max(0, _target(sec) - len(reals.get(i, [])))):
                tasks.append(gen_ai(i, j, sh[j % len(sh)], _section_seed(video_id, i) + j * 7))
        ai_paths: dict[int, list] = {}
        for i, p in (await asyncio.gather(*tasks) if tasks else []):
            if p:
                ai_paths.setdefault(i, []).append(p)

        # 3) assemble each story's image list (real first, then AI) + persist assets
        tot_real = tot_ai = 0
        for i, sec in enumerate(sections):
            imgs: list[str] = []
            for rp in reals.get(i, []):
                if rp and Path(rp).exists():
                    imgs.append(rp)
                    tot_real += 1
                    with session_scope() as s:
                        s.add(Asset(video_id=video_id, kind="image", path=rp,
                                    prompt=(sec.get("news_source") or "source"), provider="news-real",
                                    meta={"section": i, "real": True}))
            for ap in ai_paths.get(i, []):
                if ap and Path(ap).exists():
                    imgs.append(ap)
                    tot_ai += 1
                    with session_scope() as s:
                        s.add(Asset(video_id=video_id, kind="image", path=ap, prompt="", provider="ai",
                                    meta={"section": i, "ai_fill": True}))
            if not imgs:                       # safety: never leave a story blank
                res = await asyncio.to_thread(self._generate_image, _shots(sec)[0], _shots(sec)[0],
                                              str(out_dir / f"sec_{i:02d}_ph.png"),
                                              width, height, _section_seed(video_id, i), ctx, i, ["placeholder"])
                imgs = [res["path"]]
            sec["images"] = imgs
            sec["image"] = imgs[0] if imgs else None
        ctx.emit(level="success", stage=self.name,
                 message=f"Illustrated {n} stories — {tot_real} real + {tot_ai} AI (parallel, fast)")

    # ── authored visuals: real charts, scrolling pages + custom graphic cards ──
    async def _illustrate_authored(self, ctx: PipelineContext, sections: list[dict],
                                   width: int, height: int, out_dir: Path, video_id: int) -> None:
        """Each section carries sec['visual'] — either one shot dict or
        {'shots': [shot, ...]}. A shot is {kind, src?/url?/card+data?, secs?/w?}:
          kind 'scroll' → screenshot the real page and pan down it,
          kind 'chart'/'image' → fit the real image, held STILL (no shake),
          kind 'card' → render a custom infographic (stat/bar/vs/compare/scorecard).
        Shots are sized to add up to the narration length and concatenated, so a beat
        can cut source → graphic → source while the voice runs unbroken. Rendered after
        Voice, so durations are known; falls back to AI image so a beat is never blank."""
        from ..services import webshot, infographic
        import hashlib
        n = len(sections)
        pages = out_dir / "pages"; pages.mkdir(exist_ok=True)
        cards = out_dir / "cards"; cards.mkdir(exist_ok=True)
        ctx.emit(level="info", stage=self.name,
                 message=f"Authored visuals: {n} beats — real charts, scrolling pages + custom graphics…")

        def _hkey(x) -> str:
            return hashlib.md5(str(x).encode("utf-8", "ignore")).hexdigest()[:10]

        def _make_card(shot: dict, outp: str):
            fn = {"stat": infographic.stat_card, "bar": infographic.bar_compare,
                  "vs": infographic.vs_card, "compare": infographic.compare_card,
                  "scorecard": infographic.scorecard}.get((shot.get("card") or "stat").lower())
            if not fn:
                return None
            try:
                return fn(outp, **(shot.get("data") or {}))
            except Exception:
                return None

        def _render_shot(shot: dict, outp: str, sdur: float, tag: str):
            k = (shot.get("kind") or "image").lower()
            src = shot.get("src")
            if src and str(src).startswith("http"):
                src = self._download_img(src, str(out_dir / f"src_{_hkey(src)}.png"))
            fb = shot.get("fallback_src")
            try:
                if k == "scroll" and shot.get("url"):
                    shot_png = webshot.capture(shot["url"], str(pages / f"{_hkey(shot['url'])}.png"))
                    if shot_png:
                        return ffmpeg.scroll_clip(shot_png, outp, sdur, size=(width, height))
                elif k == "card":
                    cp = _make_card(shot, str(cards / f"{tag}_{_hkey(shot.get('data'))}.png"))
                    if cp and Path(cp).exists():
                        return ffmpeg.chart_clip(cp, outp, sdur, size=(width, height))
                if src and Path(src).exists():           # default + fallback: a real image
                    return ffmpeg.chart_clip(src, outp, sdur, size=(width, height))
                if fb and Path(fb).exists():
                    return ffmpeg.chart_clip(fb, outp, sdur, size=(width, height))
            except Exception as e:  # noqa: BLE001
                ctx.emit(level="debug", stage=self.name, message=f"shot {tag} failed: {str(e)[:80]}")
            return None

        made = 0
        for i, sec in enumerate(sections):
            if ctx.cancelled():
                ctx.emit(level="warn", stage=self.name, message="cancelled — stopping authored visuals")
                return
            vis = sec.get("visual") if isinstance(sec.get("visual"), dict) else {}
            shots = vis.get("shots") if isinstance(vis.get("shots"), list) and vis.get("shots") else [vis]
            dur = max(1.5, float(sec.get("duration", 0.0)) or 4.0)
            fixed = sum(float(s.get("secs") or 0) for s in shots)
            weighted = [s for s in shots if not s.get("secs")]
            rem = max(0.0, dur - fixed)
            wsum = sum(float(s.get("w") or 1) for s in weighted) or 1.0
            subclips: list[str] = []
            for j, shot in enumerate(shots):
                sdur = float(shot["secs"]) if shot.get("secs") else (rem * float(shot.get("w") or 1) / wsum)
                cp = await asyncio.to_thread(_render_shot, shot,
                                             str(out_dir / f"sec_{i:02d}_s{j}.mp4"), max(1.2, sdur),
                                             f"sec{i:02d}_{j}")
                if cp:
                    subclips.append(cp)
            if not subclips:
                ph = str(out_dir / f"sec_{i:02d}_ai0.png")
                res = await asyncio.to_thread(self._generate_image,
                                              sec.get("heading") or ctx.video.title or "AI news",
                                              sec.get("heading") or "AI news", ph, width, height,
                                              _section_seed(video_id, i), ctx, i, ["pollinations", "placeholder"])
                sec["images"] = [res["path"]]; sec["image"] = res["path"]; sec.pop("clip", None)
                ctx.emit(level="warn", stage=self.name, message=f"beat {i + 1}: no visual; AI fallback")
                continue
            if len(subclips) == 1:
                sec["clip"] = subclips[0]
            else:
                comb = str(out_dir / f"sec_{i:02d}_clip.mp4")
                try:
                    await asyncio.to_thread(ffmpeg.concat_clips, subclips, comb)
                    sec["clip"] = comb
                except Exception:
                    sec["clip"] = subclips[0]
            sec["images"] = []
            made += 1
            kinds = "+".join((s.get("kind") or "image") for s in shots)
            with session_scope() as s:
                s.add(Asset(video_id=video_id, kind="clip", path=sec["clip"], provider="authored",
                            prompt=kinds[:200], meta={"section": i, "shots": len(shots)}))
            ctx.emit(level="info", stage=self.name,
                     message=f"beat {i + 1}/{n}: {kinds} → clip ({dur:.0f}s)",
                     progress=(i + 1) / n, data={"section": i})
        ctx.emit(level="success", stage=self.name,
                 message=f"Authored visuals ready — {made}/{n} beats (real sources + custom graphics).")

    @staticmethod
    def _download_img(url: str, out_path: str) -> str | None:
        try:
            import io
            import httpx
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = None
            ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
            with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": ua}) as c:
                r = c.get(url)
                r.raise_for_status()
            im = Image.open(io.BytesIO(r.content)).convert("RGB")
            im.save(out_path)
            return out_path
        except Exception:
            return None

    # ── helpers (run in worker threads) ──────────────────────────────────
    def _generate_image(self, ai_prompt: str, query: str, out_path: str, width: int, height: int,
                        seed: int, ctx: PipelineContext, index: int, priority) -> dict:
        """Try each provider in `priority` order. Real-photo providers (realsearch=True)
        get the concise keyword QUERY that fits the narration; AI providers get the
        cinematic PROMPT. Cascade to the next provider on any failure, and to the
        offline placeholder last so a section ALWAYS ends up with an image."""
        for name in (priority or []):
            prov = _by_name("image", name)
            if prov is None:
                continue
            try:
                ok, _reason = prov.available()
            except Exception:
                ok = True
            if not ok:
                continue
            use_query = getattr(prov, "realsearch", False)
            arg = query if use_query else ai_prompt
            try:
                res = prov.generate(arg, out_path, width=width, height=height, seed=seed)
                if Path(res.path).exists() and Path(res.path).stat().st_size > 0:
                    return {"path": res.path, "provider": res.provider or prov.name,
                            "real": bool(use_query), "source": (res.meta or {}).get("source")}
                raise RuntimeError("no file on disk")
            except Exception as e:  # noqa: BLE001
                ctx.emit(level="debug", stage=self.name,
                         message=f"section {index}: {name} failed ({str(e)[:90]}); trying next")
                continue

        # Always-available offline fallback (guarded) so the stage never aborts.
        try:
            res = PlaceholderImage().generate(ai_prompt, out_path, width=width, height=height, seed=seed)
            return {"path": res.path, "provider": "placeholder", "real": False, "source": None}
        except Exception as e:  # noqa: BLE001
            ctx.emit(level="error", stage=self.name,
                     message=f"section {index}: placeholder image also failed ({e})")
            return {"path": out_path, "provider": "failed", "real": False, "source": None}

    def _fetch_broll(self, sec: dict, keywords: list, out_dir: Path, index: int,
                     orientation: str, video_id: int, ctx: PipelineContext) -> None:
        """Best-effort stock b-roll fetch; swallows all errors."""
        try:
            query = " ".join(str(k) for k in keywords[:3]).strip()
            if not query:
                return
            broll_path = str(out_dir / f"sec_{index}_broll.png")
            res = stock_mod.search_image(query, broll_path, orientation=orientation)
            if res is None:
                return
            sec.setdefault("broll", res.path)
            with session_scope() as s:
                s.add(Asset(video_id=video_id, kind="image", path=res.path,
                            prompt=query, provider=res.provider,
                            meta={"section": index, "broll": True, **(res.meta or {})}))
            ctx.emit(level="debug", stage=self.name,
                     message=f"section {index}: stock b-roll via {res.provider}",
                     data={"section": index, "broll": res.path})
        except Exception as e:  # noqa: BLE001
            ctx.emit(level="debug", stage=self.name,
                     message=f"section {index}: stock b-roll skipped ({e})")
