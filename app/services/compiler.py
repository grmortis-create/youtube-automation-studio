"""Long-form compilation agent — many clips → one YouTube video.

Give it clips (found by the hunter, remixed, or cut in the Clip Studio) and it:

1. **plans the episode** with the LLM: a searchable title, thumbnail words, a
   cold-open intro, one spoken line before each clip (a countdown by default,
   best clip last), chapter names and an outro — grounded in each clip's
   transcript, title and the theme's news;
2. **voices** every line (edge-tts, word-timed);
3. **renders** each clip at 16:9 through the smart engine (vertical clips sit
   over a blurred fill; captions only where the clip has none burned in; a
   credit banner on every clip), and a bridge card before each one (the clip's
   own frame, blurred, with the number and the narration);
4. **joins** intro → (bridge → clip)×N → outro, makes a thumbnail, writes a
   description with chapters and a credit line per clip;
5. saves a ``Video`` (READY) — so it lands in the Library and the Publish queue
   like any studio video (upload stays a human decision).
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..config import OUTPUTS_DIR, ROOT, THUMBS_DIR, settings
from ..db import session_scope
from ..models import Clip, FoundClip, Video, VideoStatus
from . import ffmpeg

log = logging.getLogger("compiler")

W, H, FPS = 1920, 1080, 30
FONTS = ROOT / "app" / "vendor" / "assets" / "fonts"
_ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


# ── inputs ─────────────────────────────────────────────────────────────────
def _items(found_ids: list[int] | None, clip_ids: list[int] | None, emit) -> list[dict]:
    from . import hunter, sources, transcribe
    items: list[dict] = []
    for fid in found_ids or []:
        with session_scope() as s:
            f = s.get(FoundClip, fid)
            row = f.model_dump() if f else None
        if not row:
            continue
        if not row.get("local_path") or not Path(row["local_path"]).exists():
            try:
                hunter.download_found(fid)
                with session_scope() as s:
                    row = s.get(FoundClip, fid).model_dump()
            except Exception as e:  # noqa: BLE001
                if emit:
                    emit(level="warn", stage="compile", message=f"skip #{fid}: {str(e)[:120]}")
                continue
        info = sources.sidecar(row["local_path"])
        items.append({"path": row["local_path"], "title": row.get("title") or info.get("title") or "",
                      "creator": row.get("creator") or info.get("creator") or "",
                      "platform": row.get("platform") or info.get("platform") or "",
                      "url": row.get("url") or info.get("webpage_url") or "",
                      "score": float(row.get("score") or 0), "views": int(row.get("views") or 0),
                      "news": (row.get("meta") or {}).get("news") or [], "found_id": fid})
    for cid in clip_ids or []:
        with session_scope() as s:
            c = s.get(Clip, cid)
            row = c.model_dump() if c else None
        if not row:
            continue
        # a clip renders from its SOURCE window (16:9 here), not its 9:16 file
        src = row.get("source_path")
        if not src or not Path(src).exists():
            continue
        info = (row.get("meta") or {}).get("source") or sources.sidecar(src)
        items.append({"path": src, "start": float(row["start_sec"]), "end": float(row["end_sec"]),
                      "title": row.get("title") or info.get("title") or "",
                      "creator": info.get("creator") or "", "platform": info.get("platform") or "",
                      "url": info.get("webpage_url") or info.get("source_url") or "",
                      "score": float(row.get("score") or 0), "views": 0, "news": [], "clip_id": cid,
                      "voice_words": (row.get("options") or {}).get("voice_words")})
    from .hunter import unsafe
    kept = []
    for it in items:
        try:
            tr = transcribe.transcribe(it["path"])
            a, b = it.get("start", 0.0), it.get("end", 1e9)
            it["transcript"] = " ".join(w["word"] for w in tr["words"] if a <= w["start"] < b)[:900]
        except Exception:  # noqa: BLE001
            it["transcript"] = ""
        # an entertainment compilation never carries a tragedy, whatever the hunt kept
        if unsafe(it["title"], strict=False) or unsafe(it["transcript"], strict=False) \
                or unsafe(it["title"]):
            if emit:
                emit(level="warn", stage="compile", message=f"left out (sensitive topic): {it['title'][:70]}")
            continue
        kept.append(it)
    return kept


# ── plan ───────────────────────────────────────────────────────────────────
def plan_episode(items: list[dict], *, theme: str, channel: dict | None, title_hint: str = "") -> dict:
    from ..providers import llm
    brief = [{"i": i, "title": it["title"][:120], "creator": it["creator"], "platform": it["platform"],
              "views": it["views"], "score": round(it["score"]), "said": it["transcript"][:500]}
             for i, it in enumerate(items)]
    from .hunter import unsafe
    news = sorted({n for it in items for n in it.get("news", []) if not unsafe(n)})[:8]
    prompt = (
        f"Plan a YouTube long-form compilation about: {theme}.\n"
        + (f"Working title idea: {title_hint}\n" if title_hint else "")
        + f"Channel: {json.dumps(channel or {}, ensure_ascii=False)[:400]}\n"
        f"Today's news for the theme: {news}\n"
        f"Clips (i = index):\n{json.dumps(brief, ensure_ascii=False)[:9000]}\n\n"
        "Rules: order the clips as a countdown that ends on the strongest (use score/views and how good "
        "the moment sounds); you may drop weak or duplicate clips. Every spoken line is ONE or TWO short "
        "sentences that set up the next clip WITHOUT spoiling its punchline, grounded only in the clip "
        "info (names spelled as in titles/creators; no invented drama). Never frame the video around "
        "death, tragedy, crime or anyone's suffering — it is an entertainment compilation. The title is searchable "
        "(name + what happens, 50-70 chars, no clickbait it can't pay off). Thumbnail text: 0-3 words "
        "that add NEW info. Intro: 2-3 sentences, hook first. Outro: 1-2 sentences + ask for a comment.\n"
        'JSON: {"title": "...", "thumbnail_text": "...", "intro": "...", "outro": "...", '
        '"description": "2-3 sentences", "tags": ["..."], '
        '"segments": [{"i": 0, "label": "Number 10", "heading": "chapter title (max 6 words)", '
        '"line": "spoken setup"}]}')
    raw = llm.complete("You are a YouTube compilation editor and scriptwriter. JSON only.", prompt,
                       max_tokens=2200, temperature=0.6, want_json=True)
    try:
        data = json.loads(re.search(r"\{.*\}", raw or "", re.S).group(0))
    except Exception:  # noqa: BLE001
        data = {}
    segs = []
    seen: set[int] = set()
    for s in data.get("segments") or []:
        try:
            i = int(s.get("i"))
        except (TypeError, ValueError):
            continue
        if 0 <= i < len(items) and i not in seen:
            seen.add(i)
            segs.append({"i": i, "label": str(s.get("label") or "").strip()[:30],
                         "heading": str(s.get("heading") or items[i]["title"]).strip()[:60],
                         "line": str(s.get("line") or "").strip()[:300]})
    if not segs:   # fallback: countdown by score, best last
        order = sorted(range(len(items)), key=lambda i: items[i]["score"])
        n = len(order)
        segs = [{"i": i, "label": f"Number {n - k}", "heading": items[i]["title"][:60], "line": ""}
                for k, i in enumerate(order)]
    return {"title": str(data.get("title") or f"Best {theme} moments this week").strip()[:95],
            "thumbnail_text": str(data.get("thumbnail_text") or "").strip()[:28],
            "intro": str(data.get("intro") or f"These are the {theme} moments everyone is talking about.").strip(),
            "outro": str(data.get("outro") or "Which one was the best? Tell me in the comments.").strip(),
            "description": str(data.get("description") or "").strip(),
            "tags": [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()][:15],
            "segments": segs}


# ── rendering helpers ──────────────────────────────────────────────────────
def _ass_path(p: Path) -> str:
    return str(p.resolve()).replace("\\", "/").replace(":", "\\:")


def _card_ass(out: Path, big: str, small: str, dur: float) -> Path:
    def esc(t: str) -> str:
        return t.replace("{", "(").replace("}", ")").replace("\n", " ")
    out.write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Big,Anton,150,&H0034E2FF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,2,0,1,7,3,5,120,120,0,1
Style: Small,Montserrat Black,62,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,5,2,2,160,160,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:{int(dur // 60):02d}:{dur % 60:05.2f},Big,,0,0,0,,{{\\fad(150,150)}}{esc(big.upper())}
Dialogue: 0,0:00:00.15,0:{int(dur // 60):02d}:{dur % 60:05.2f},Small,,0,0,0,,{{\\fad(200,150)}}{esc(small)}
""", "utf-8")
    return out


def _frame(src: str, at: float, out: Path) -> Path:
    ffmpeg.run(["-ss", f"{max(0.0, at):.2f}", "-i", src, "-frames:v", "1", str(out)])
    return out


def _card(frame: Path, voice: str | None, big: str, small: str, out: Path, *, min_dur: float = 2.5) -> Path:
    """A bridge/intro/outro card: the frame blurred + dimmed, the frame itself
    small in the middle, big + small text, and the narration (if any)."""
    vdur = ffmpeg.media_duration(voice) if voice else 0.0
    dur = max(min_dur, vdur + 0.35)
    ass = _card_ass(out.with_suffix(".ass"), big, small, dur)
    vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:3,"
          f"eq=brightness=-0.18[bg];[0:v]scale=-2:{int(H * 0.62)}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-40,"
          f"subtitles='{_ass_path(ass)}':fontsdir='{_ass_path(FONTS)}',format=yuv420p[v]")
    args = ["-loop", "1", "-i", str(frame)]
    if voice:
        args += ["-i", voice]
        amap = ["-map", "1:a", "-af", f"apad,atrim=0:{dur:.3f}"]
    else:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
        amap = ["-map", "1:a"]
    ffmpeg.run([*args, "-filter_complex", vf, "-map", "[v]", *amap, "-t", f"{dur:.3f}", *_ENC, str(out)])
    return out


def _normalise(src: str, out: Path) -> Path:
    """Re-encode a rendered clip to the episode's exact format (concat-safe)."""
    ffmpeg.run(["-i", src, "-vf", f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p", *_ENC, str(out)])
    return out


def _fit_clip(src: str, a: float, b: float, out: Path) -> Path:
    """Classic fallback: whole frame over a blurred fill, at 16:9."""
    vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=26:3[bg];"
          f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    ffmpeg.run(["-ss", f"{a:.3f}", "-i", src, "-t", f"{max(1.0, b - a):.3f}", "-filter_complex", vf,
                "-map", "[v]", "-map", "0:a?", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", *_ENC, str(out)])
    return out


def _thumbnail(frame: Path, text: str, out: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    im = Image.open(frame).convert("RGB")
    bg = im.resize((1280, int(1280 * im.height / im.width))) if im.width >= im.height else None
    if bg is None or bg.height < 720:
        base = im.copy()
        base = base.resize((1280, max(720, int(1280 * im.height / im.width))))
        canvas = base.crop((0, (base.height - 720) // 2, 1280, (base.height - 720) // 2 + 720))
        canvas = canvas.filter(ImageFilter.GaussianBlur(18))
        fg = im.copy()
        fg.thumbnail((1280, 700))
        canvas.paste(fg, ((1280 - fg.width) // 2, (720 - fg.height) // 2))
    else:
        canvas = bg.crop((0, (bg.height - 720) // 2, 1280, (bg.height - 720) // 2 + 720))
    if text:
        draw = ImageDraw.Draw(canvas)
        try:
            font = ImageFont.truetype(str(FONTS / "Anton-Regular.ttf"), 150)
        except Exception:  # noqa: BLE001
            font = ImageFont.load_default()
        t = text.upper()
        box = draw.textbbox((0, 0), t, font=font)
        x, y = 60, 720 - (box[3] - box[1]) - 70
        draw.text((x, y), t, font=font, fill=(255, 226, 52), stroke_width=10, stroke_fill=(0, 0, 0))
    canvas.save(out, "JPEG", quality=92)
    return out


def _fmt_ts(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ── the agent ──────────────────────────────────────────────────────────────
def compile_longform(*, found_ids: list[int] | None = None, clip_ids: list[int] | None = None,
                     theme: str = "", channel_id: int | None = None, title: str = "",
                     emit: Callable | None = None, cancelled: Callable[[], bool] | None = None) -> dict:
    from ..models import Channel
    from ..providers import tts
    from . import remix, smartclip
    emit = emit or (lambda **k: None)
    cancelled = cancelled or (lambda: False)
    items = _items(found_ids, clip_ids, emit)
    if len(items) < 2:
        raise ValueError("a compilation needs at least 2 usable clips")
    channel = {}
    if channel_id:
        with session_scope() as s:
            ch = s.get(Channel, channel_id)
            if ch:
                channel = {"name": ch.name, "niche": ch.niche, "persona": ch.persona}
    emit(level="info", stage="plan", message=f"Planning the episode from {len(items)} clips…", progress=0.05)
    plan = plan_episode(items, theme=theme or "best moments", channel=channel, title_hint=title)
    emit(level="info", stage="plan", message=f"“{plan['title']}” — {len(plan['segments'])} segments",
         data={"plan": plan}, progress=0.12)

    with session_scope() as s:
        v = Video(channel_id=channel_id, title=plan["title"], topic=theme or plan["title"], fmt="long",
                  status=VideoStatus.ASSEMBLED, privacy=settings.get("default_privacy", "private"),
                  meta={"kind": "compilation", "plan": plan, "found_ids": found_ids or [],
                        "clip_ids": clip_ids or []})
        s.add(v)
        s.flush()
        s.refresh(v)
        vid = v.id
    wd = OUTPUTS_DIR / f"video_{vid}" / "compile"
    wd.mkdir(parents=True, exist_ok=True)
    voice = settings.get("compile_voice") or settings.get("remix_voice")
    parts: list[Path] = []
    chapters: list[tuple[float, str]] = []
    credits: list[str] = []
    t = 0.0
    try:
        # intro over the strongest clip's frame
        star = items[plan["segments"][-1]["i"]]
        f0 = _frame(star["path"], star.get("start", 0.0) + 1.0, wd / "intro.png")
        vo = tts.synthesize(plan["intro"], str(wd / "intro.mp3"), voice=voice).audio_path
        parts.append(_card(f0, vo, plan["thumbnail_text"] or theme or "", plan["title"], wd / "p000_intro.mp4"))
        chapters.append((0.0, "Intro"))
        t += ffmpeg.media_duration(str(parts[-1]))
        n = len(plan["segments"])
        for k, seg in enumerate(plan["segments"]):
            if cancelled():
                raise RuntimeError("cancelled")
            it = items[seg["i"]]
            emit(level="info", stage="render", message=f"Segment {k + 1}/{n}: {seg['heading'][:50]}",
                 progress=0.15 + 0.7 * k / max(1, n))
            a = float(it.get("start", 0.0))
            b = float(it.get("end") or ffmpeg.media_duration(it["path"]))
            fr = _frame(it["path"], a + min(1.0, (b - a) / 3), wd / f"f{k:02d}.png")
            vo = (tts.synthesize(seg["line"], str(wd / f"vo{k:02d}.mp3"), voice=voice).audio_path
                  if seg.get("line") else None)
            parts.append(_card(fr, vo, seg.get("label") or f"#{n - k}", seg["heading"], wd / f"p{k + 1:03d}a.mp4"))
            t += ffmpeg.media_duration(str(parts[-1]))
            chapters.append((t, seg["heading"]))
            who = it["creator"] if str(it["creator"]).startswith("@") else ("@" + it["creator"] if it["creator"] else "")
            banner = f"VIA {who}" + (f" ON {remix._PLAT_NAMES.get(it['platform'], '').upper()}"
                                     if it["platform"] in remix._PLAT_NAMES else "") if who else ""
            rendered = wd / f"c{k:02d}.mp4"
            try:
                burned = remix.detect_burned_captions(it["path"])
                smartclip.render_window(it["path"], a, b, str(rendered), aspect="16:9", layout="fit",
                                        pacing="natural", captions=not burned, title_card=False,
                                        words=it.get("voice_words"), banner=banner)
                clip_part = _normalise(str(rendered), wd / f"p{k + 1:03d}b.mp4")
            except Exception as e:  # noqa: BLE001
                emit(level="warn", stage="render", message=f"smart render failed ({str(e)[:100]}) — classic fit")
                clip_part = _fit_clip(it["path"], a, b, wd / f"p{k + 1:03d}b.mp4")
            parts.append(clip_part)
            t += ffmpeg.media_duration(str(clip_part))
            if who:
                credits.append(f"{_fmt_ts(chapters[-1][0])} {seg['heading']} — {who}"
                               + (f" ({remix._PLAT_NAMES.get(it['platform'], it['platform'])})" if it["platform"] else "")
                               + (f" {it['url']}" if it.get("url") else ""))
        last = items[plan["segments"][-1]["i"]]
        fo = _frame(last["path"], float(last.get("start", 0.0)) + 0.5, wd / "outro.png")
        vo = tts.synthesize(plan["outro"], str(wd / "outro.mp3"), voice=voice).audio_path
        parts.append(_card(fo, vo, "Your pick?", "Subscribe for the next one", wd / "p999_outro.mp4", min_dur=4.0))

        emit(level="info", stage="assemble", message=f"Joining {len(parts)} parts…", progress=0.88)
        final = OUTPUTS_DIR / f"video_{vid}" / "final.mp4"
        ffmpeg.concat_clips([str(p) for p in parts], str(final))
        thumb = _thumbnail(f0, plan["thumbnail_text"], THUMBS_DIR / f"video_{vid}.jpg")
        dur = ffmpeg.media_duration(str(final))
        desc = (plan["description"] + "\n\n⏱ Chapters\n" +
                "\n".join(f"{_fmt_ts(c[0])} {c[1]}" for c in chapters) +
                ("\n\n🎥 Clip credits\n" + "\n".join(credits) if credits else "")).strip()
        with session_scope() as s:
            v = s.get(Video, vid)
            v.video_path, v.thumbnail_path = str(final), str(thumb)
            v.description, v.tags = desc[:4900], plan["tags"]
            v.duration_sec = dur
            v.status = VideoStatus.READY
            v.meta = {**(v.meta or {}), "thumbnail_text": plan["thumbnail_text"], "chapters": chapters,
                      "credits": credits}
            v.updated_at = datetime.utcnow()
            s.add(v)
        shutil.rmtree(wd, ignore_errors=True)
        try:
            from .notify import notify
            notify("ready", f"🎬 Compilation ready: {plan['title']}", "Waiting for your review in Publish.")
        except Exception:  # noqa: BLE001
            pass
        emit(level="success", stage="compile", message=f"Long-form ready ({_fmt_ts(dur)}): {plan['title']}",
             progress=1.0)
        return {"video_id": vid, "video_path": str(final), "duration": dur, "title": plan["title"]}
    except Exception as e:
        with session_scope() as s:
            v = s.get(Video, vid)
            if v:
                v.status = VideoStatus.FAILED
                v.meta = {**(v.meta or {}), "last_error": str(e)[:400]}
                s.add(v)
        raise


def run_compile_job(job_id: int, params: dict, emit, cancelled) -> dict:
    """JobType.COMPILE handler: {found_ids | clip_ids, theme, channel_id, title}."""
    return compile_longform(found_ids=params.get("found_ids"), clip_ids=params.get("clip_ids"),
                            theme=params.get("theme") or "", channel_id=params.get("channel_id"),
                            title=params.get("title") or "", emit=emit, cancelled=cancelled)
