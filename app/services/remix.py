"""Remix — turn a found clip into a postable short that is clearly OURS.

A straight re-upload is what platforms bury (YouTube "reused content", TikTok
duplicate suppression). A remix adds an editorial layer on top of the source:

* **a researched package** — title, hook, captions, tags per platform
  (:mod:`app.services.metadata`), grounded in the clip and today's news;
* **a new voice** (optional) — an AI narrator either opens with a spoken hook
  (``intro``) or tells the story over the clip (``commentary``); the original
  sound ducks under the voice and comes back in the gaps;
* **top-tier subtitles** — the engine's layered captions, word-synced; skipped
  automatically when the source already has captions burned in (OCR check),
  so there are never two caption layers;
* **smart framing** — landscape sources become 9:16 with face tracking;
* **credit** — a "VIA @CREATOR ON TIKTOK" line on screen and in every caption.

Result: a Clip row (origin ``remix``, status ``ready``), optionally queued as
social posts for each platform at its best time.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable

from ..config import CLIPS_DIR, settings
from ..db import session_scope
from ..models import Clip, FoundClip
from . import ffmpeg

log = logging.getLogger("remix")

_PLAT_NAMES = {"youtube": "YouTube", "tiktok": "TikTok", "twitch": "Twitch", "kick": "Kick",
               "reddit": "Reddit", "x": "X", "instagram": "Instagram", "facebook": "Facebook"}


# ── checks ─────────────────────────────────────────────────────────────────
def detect_burned_captions(path: str, *, samples: int = 6) -> bool:
    """True when the video already shows changing subtitle text in the middle /
    lower part of the frame (a watermark or a fixed headline does not count)."""
    try:
        import cv2
        from rapidocr_onnxruntime import RapidOCR
    except Exception:  # noqa: BLE001
        return False
    try:
        cap = cv2.VideoCapture(path)
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if n <= 0:
            return False
        ocr = RapidOCR()
        texts: list[str] = []
        hits = 0
        for i in range(samples):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * (i + 0.5) / samples))
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            scale = 540 / max(1, w)
            small = cv2.resize(frame, (540, int(h * scale)))
            sh, sw = small.shape[:2]
            res, _ = ocr(small)
            frame_txt = []
            for box, txt, conf in (res or []):
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
                bw, bh = max(xs) - min(xs), max(ys) - min(ys)
                # subtitles are BIG, centred and wide; chat overlays, HUDs and
                # tickers are small and sit at the edges
                if (0.28 * sh <= cy <= 0.88 * sh and 0.25 * sw <= cx <= 0.75 * sw
                        and bw >= 0.22 * sw and bh >= 0.028 * sh
                        and conf > 0.6 and len(txt.strip()) >= 2):
                    frame_txt.append(txt.strip().lower())
            if frame_txt:
                hits += 1
                texts.append(" ".join(frame_txt))
        cap.release()
        # captions CHANGE between samples; a logo or sticker repeats
        return hits >= max(3, samples // 2) and len(set(texts)) >= 3
    except Exception as e:  # noqa: BLE001
        log.debug("caption OCR failed: %s", e)
        return False


def _dims(path: str) -> tuple[int, int, float]:
    import subprocess
    try:
        out = subprocess.run([str(Path(__file__).resolve().parents[2] / "tools" / "ffmpeg" / "ffprobe.exe"),
                              "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height:format=duration", "-of", "json", path],
                             capture_output=True, text=True, timeout=30).stdout
        d = json.loads(out or "{}")
        st = (d.get("streams") or [{}])[0]
        return int(st.get("width") or 0), int(st.get("height") or 0), float((d.get("format") or {}).get("duration") or 0)
    except Exception:  # noqa: BLE001
        return 0, 0, ffmpeg.media_duration(path)


# ── voice-over ─────────────────────────────────────────────────────────────
def write_voiceover(*, mode: str, transcript: str, title: str, creator: str, platform: str,
                    news: list[str], duration: float, hook: str) -> list[dict]:
    """Narration lines with start times: [{"at": seconds, "text": "..."}]."""
    from ..providers import llm
    words_budget = int(max(8, duration * 2.3)) if mode == "commentary" else 14
    prompt = (
        f"Write a voice-over for a short vertical clip ({duration:.0f}s).\n"
        f"Mode: {mode}. "
        + ("ONE spoken hook line (max 14 words) that plays over the first seconds, then the original "
           "audio takes over. Make the viewer need to see what happens. "
           if mode == "intro" else
           f"Tell the story over the clip in 3-6 short lines (about {words_budget} words total), "
           "spaced so the original audio can breathe between lines; first line is the hook. ")
        + "Ground it ONLY in the facts below; never invent names, numbers, outcomes or drama "
          "(no 'cheating', 'exposed', 'caught' unless stated). Spell names as in the clip title and "
          "creator — the transcript is machine-made and can misspell them. "
          "Spoken English, punchy, no emojis, no hashtags.\n"
        f"Clip title: {title}\nCreator: {creator} ({platform})\nOn-screen hook idea: {hook}\n"
        f"What is said in the clip: {transcript[:1500] or '(no speech — music or visuals only)'}\n"
        f"News context: {'; '.join(news[:5])}\n\n"
        'JSON: {"lines": [{"at": seconds_from_start, "text": "..."}]}')
    raw = llm.complete("You write tight short-form voice-overs. JSON only.", prompt,
                       max_tokens=500, temperature=0.7, want_json=True)
    try:
        data = json.loads(re.search(r"\{.*\}", raw or "", re.S).group(0))
    except Exception:  # noqa: BLE001
        data = {}
    lines = []
    for it in (data.get("lines") or []):
        txt = str(it.get("text") or "")
        txt = re.sub(r"[\ud800-\udfff]", "", txt)          # broken surrogates from the model
        txt = re.sub(r"\s+", " ", txt).strip()
        if not txt:
            continue
        at = max(0.0, min(float(it.get("at") or 0.0), max(0.0, duration - 2.0)))
        lines.append({"at": round(at, 2), "text": txt})
    if mode == "intro":
        lines = lines[:1]
        if lines:
            lines[0]["at"] = 0.0
    return sorted(lines, key=lambda x: x["at"])


def build_voiced_source(src: str, lines: list[dict], out: str, *, voice: str,
                        duck_db: float, workdir: Path) -> tuple[str, list[dict]]:
    """Synthesize each line, place it on the timeline and mix it over the
    source audio (ducked under the voice). Returns (path, voice words in source time)."""
    from ..providers import tts
    workdir.mkdir(parents=True, exist_ok=True)
    pieces: list[tuple[float, str, float]] = []
    words: list[dict] = []
    cursor = 0.0
    for i, ln in enumerate(lines):
        at = max(ln["at"], cursor)
        res = tts.synthesize(ln["text"], str(workdir / f"vo_{i:02d}.mp3"), voice=voice)
        pieces.append((at, res.audio_path, res.duration))
        for w in res.words:
            words.append({"word": w.word, "start": round(at + w.start, 3), "end": round(at + w.end, 3)})
        cursor = at + res.duration + 0.25
    if not pieces:
        return src, []
    w, h, dur = _dims(src)
    has_audio = _has_audio(src)
    args: list[str] = ["-i", src]
    for _, p, _ in pieces:
        args += ["-i", p]
    delayed = []
    for k, (at, _, _) in enumerate(pieces, start=1):
        ms = int(at * 1000)
        delayed.append(f"[{k}:a]adelay={ms}|{ms},aresample=48000[v{k}]")
    vmix = "".join(f"[v{k}]" for k in range(1, len(pieces) + 1))
    filt = ";".join(delayed) + f";{vmix}amix=inputs={len(pieces)}:normalize=0,apad[vo]"
    if has_audio:
        # The voice keys a compressor on the source: while the narrator talks the
        # source drops by roughly |duck_db|, and it swells back in the gaps.
        ratio = max(2.0, min(20.0, abs(float(duck_db)) / 1.2))
        filt += (f";[vo]asplit=2[vo1][vo2];[0:a]aresample=48000[src];"
                 f"[src][vo1]sidechaincompress=threshold=0.015:ratio={ratio:.1f}:attack=15:release=450[duck];"
                 f"[duck][vo2]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        filt += ";[vo]anull[a]"
    ffmpeg.run([*args, "-filter_complex", filt, "-map", "0:v:0", "-map", "[a]",
                "-t", f"{dur:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart", out])
    return out, words


def _has_audio(path: str) -> bool:
    import subprocess
    try:
        out = subprocess.run([str(Path(__file__).resolve().parents[2] / "tools" / "ffmpeg" / "ffprobe.exe"),
                              "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                              "-of", "csv=p=0", path], capture_output=True, text=True, timeout=30).stdout
        return bool(out.strip())
    except Exception:  # noqa: BLE001
        return True


def _merge_words(original: list[dict], voice: list[dict]) -> list[dict]:
    """Caption track: voice-over words win where they play; source speech elsewhere."""
    if not voice:
        return original
    spans = []
    for w in voice:
        if spans and w["start"] - spans[-1][1] < 0.6:
            spans[-1][1] = w["end"]
        else:
            spans.append([w["start"], w["end"]])
    keep = [w for w in original if not any(a - 0.2 <= w["start"] <= b + 0.2 for a, b in spans)]
    return sorted(keep + voice, key=lambda w: w["start"])


# ── the remix ──────────────────────────────────────────────────────────────
def remix_found(found_id: int, *, voiceover: str | bool | None = None, caption_preset: str | None = None,
                platforms: list[str] | None = None, post: bool = False, channel_id: int | None = None,
                emit: Callable | None = None, cancelled: Callable[[], bool] | None = None) -> dict:
    from . import hunter, metadata, smartclip, sources, transcribe
    with session_scope() as s:
        f = s.get(FoundClip, found_id)
        if not f:
            raise ValueError("found clip not found")
        found = f.model_dump()
    if not found.get("local_path") or not Path(found["local_path"]).exists():
        if emit:
            emit(level="info", stage="remix", message="Downloading the source first…")
        hunter.download_found(found_id)
        with session_scope() as s:
            found = s.get(FoundClip, found_id).model_dump()
    src = found["local_path"]
    info = {**sources.sidecar(src)}
    # the hunter knows who is ON SCREEN (the channel it searched); the download's
    # metadata can name a re-uploader or the viewer who made a Twitch clip
    if found.get("creator") and found.get("platform") in ("twitch", "kick"):
        info["creator"] = found["creator"]
    info.setdefault("creator", found.get("creator"))
    info.setdefault("platform", found.get("platform"))
    info.setdefault("title", found.get("title"))
    w, h, dur = _dims(src)
    platforms = platforms or ["youtube", "tiktok", "instagram", "facebook"]
    news_ctx = [n for n in ((found.get("meta") or {}).get("news") or []) if not hunter.unsafe(n)]

    if emit:
        emit(level="info", stage="remix", message=f"Remixing “{(found.get('title') or '')[:60]}”…")
    tr = transcribe.transcribe(src)
    words = [{"word": x["word"], "start": x["start"], "end": x["end"]} for x in tr.get("words", [])]
    transcript = " ".join(x["word"] for x in words)

    # 1) window: keep short finds whole; long ones → the strongest window
    max_len = float(settings.get("remix_max_seconds", 75))
    start, end = 0.0, dur
    if dur > max_len + 5:
        from .clipper import suggest_clips
        try:
            best = suggest_clips(source_path=src, count=1, target=min(45.0, max_len), persist=False)
            if best:
                start, end = best[0]["start_sec"], best[0]["end_sec"]
        except Exception:  # noqa: BLE001
            end = max_len
        end = min(end, start + max_len)

    # 2) researched package + hook
    credit = sources.credit_line(info).replace("🎥 ", "Credit: ") if settings.get("remix_credit", True) else ""
    if emit:
        emit(level="info", stage="remix", message="Researching the title and tags…")
    pkg = metadata.write_package(transcript_words=words, source=info, theme=found.get("theme") or "",
                                 news=news_ctx, platforms=platforms, credit=credit)
    hook = pkg.get("hook") or found.get("title") or ""

    # 3) voice-over
    mode = voiceover
    if mode in (None, True, "auto"):
        mode = ("commentary" if len(words) < 15 else "intro") if settings.get("remix_voiceover", True) else "none"
    if mode is False:
        mode = "none"
    workdir = CLIPS_DIR / f"_remix_{found_id}"
    voiced, voice_words = src, []
    lines: list[dict] = []
    if mode in ("intro", "commentary"):
        if emit:
            emit(level="info", stage="remix", message=f"Writing and recording the voice-over ({mode})…")
        try:
            lines = write_voiceover(mode=mode, transcript=transcript, title=found.get("title") or "",
                                    creator=info.get("creator") or "", platform=info.get("platform") or "",
                                    news=news_ctx, duration=end - start, hook=hook)
            lines = [{"at": ln["at"] + start, "text": ln["text"]} for ln in lines]
            voiced, voice_words = build_voiced_source(
                src, lines, str(workdir / "voiced.mp4"), voice=settings.get("remix_voice"),
                duck_db=float(settings.get("remix_original_gain_db", -16)), workdir=workdir)
        except Exception as e:  # noqa: BLE001
            if emit:
                emit(level="warn", stage="remix", message=f"voice-over skipped: {e}")
            voiced, voice_words = src, []

    # 4) captions — never on top of burned-in ones
    burned = detect_burned_captions(src)
    caption_words = _merge_words(words, voice_words)
    captions_on = not burned and bool(caption_words)
    if emit and burned:
        emit(level="info", stage="remix", message="Source already has captions burned in — not adding a second layer")

    # 5) render
    with session_scope() as s:
        c = Clip(source_path=voiced, origin="remix", title=pkg["youtube"]["title"][:120],
                 caption=pkg.get("tiktok", {}).get("caption") or pkg["youtube"]["description"],
                 hashtags=pkg["youtube"]["hashtags"], start_sec=round(start, 2), end_sec=round(end, 2),
                 aspect="9:16", status="rendering", score=found.get("score") or 0, auto=True,
                 words=transcribe.words_in(caption_words, start, end),
                 options={"engine": "smart", "heading": hook, "voice_words": caption_words,
                          "captions": captions_on, "pacing": "natural",
                          "caption_preset": caption_preset or settings.get("remix_caption_preset")
                          or settings.get("clip_caption_preset", "pop")},
                 meta={"found_id": found_id, "source": info, "credit": credit, "package": pkg,
                       "voiceover": mode, "voiceover_lines": lines, "burned_captions": burned})
        s.add(c)
        s.flush()
        s.refresh(c)
        clip_id = c.id
    out = str(CLIPS_DIR / f"clip_{clip_id}" / f"clip_{clip_id}_9x16.mp4")
    banner = ""
    if credit and info.get("creator"):
        who = info["creator"] if str(info["creator"]).startswith("@") else "@" + str(info["creator"])
        banner = f"VIA {who}" + (f" ON {_PLAT_NAMES.get(info.get('platform'), '')}" if info.get("platform") in _PLAT_NAMES else "")
    preset = caption_preset or settings.get("remix_caption_preset") or settings.get("clip_caption_preset", "pop")
    from .clipper import _CLASSIC_TO_PRESET
    preset = _CLASSIC_TO_PRESET.get(preset, preset)
    try:
        if emit:
            emit(level="info", stage="remix", message="Rendering the short (smart framing + captions)…")
        res = smartclip.render_window(voiced, start, end, out, title=hook, aspect="9:16", pacing="natural",
                                      caption_preset=preset, captions=captions_on,
                                      words=caption_words, banner=banner, emit=emit, cancelled=cancelled)
        out = res.get("output_path") or out
    except Exception as e:  # noqa: BLE001
        if emit:
            emit(level="warn", stage="remix", message=f"smart render failed ({e}) — classic render")
        from .clipper import render_clip
        with session_scope() as s:
            cc = s.get(Clip, clip_id)
            cc.options = {**(cc.options or {}), "engine": "classic", "voice_words": None}
            s.add(cc)
        out = render_clip(clip_id, emit=emit)["out_path"]
    secs = round(ffmpeg.media_duration(out), 1)
    with session_scope() as s:
        cc = s.get(Clip, clip_id)
        cc.status, cc.out_path = "ready", out
        cc.meta = {**(cc.meta or {}), "seconds": secs}
        cc.updated_at = datetime.utcnow()
        s.add(cc)
        f = s.get(FoundClip, found_id)
        f.status, f.clip_id = "remixed", clip_id
        f.updated_at = datetime.utcnow()
        s.add(f)
    shutil.rmtree(workdir / "tmp", ignore_errors=True)
    result = {"clip_id": clip_id, "out_path": out, "seconds": secs, "title": pkg["youtube"]["title"],
              "voiceover": mode, "captions": captions_on}
    if post:
        result["posts"] = queue_posts(clip_id, platforms, when="best")
        with session_scope() as s:
            f = s.get(FoundClip, found_id)
            f.status = "posted"
            s.add(f)
    if emit:
        emit(level="success", stage="remix", message=f"Remix ready: {pkg['youtube']['title'][:70]} ({secs}s)")
    return result


def queue_posts(clip_id: int, platforms: list[str], *, when: str = "best") -> list[int]:
    """One SocialPost per platform from the clip's researched package.
    ``when``: "best" (each platform's next best slot), "now" (publish job now)
    or an ISO time."""
    from . import besttime, metadata, social_publish
    with session_scope() as s:
        c = s.get(Clip, clip_id)
        if not c:
            raise ValueError("clip not found")
        pkg = (c.meta or {}).get("package") or {}
        title, caption, tags = c.title, c.caption, list(c.hashtags or [])
    ids = []
    for p in platforms:
        fields = metadata.post_fields(pkg, p) if pkg else {"title": title, "caption": caption,
                                                            "hashtags": tags, "tags": []}
        sched = None
        if when == "best":
            sched = social_publish._iso_to_naive_utc(besttime.next_slot_iso(p))
        elif when not in ("now", "", None):
            sched = social_publish._iso_to_naive_utc(when)
        pid = social_publish.create_post(platform=p, clip_id=clip_id, title=fields["title"],
                                         caption=fields["caption"], hashtags=fields["hashtags"],
                                         scheduled_at=sched,
                                         meta={"tags": fields.get("tags") or [], "privacy": "public"})
        ids.append(pid)
    if when == "now" and ids:
        social_publish.submit_publish(ids)
    return ids


def remix_many(found_ids: list[int], *, emit=None, cancelled=None, voiceover=None,
               platforms: list[str] | None = None, post: bool = False) -> list[dict]:
    made = []
    for i, fid in enumerate(found_ids):
        if cancelled and cancelled():
            break
        try:
            if emit:
                emit(level="info", stage="remix", message=f"Remix {i + 1}/{len(found_ids)}",
                     progress=i / max(1, len(found_ids)))
            made.append(remix_found(fid, voiceover=voiceover, platforms=platforms, post=post,
                                    emit=emit, cancelled=cancelled))
        except Exception as e:  # noqa: BLE001
            if emit:
                emit(level="warn", stage="remix", message=f"remix of #{fid} failed: {str(e)[:200]}")
    return made


def run_remix_job(job_id: int, params: dict, emit, cancelled) -> dict:
    """JobType.REMIX handler: {found_ids: [...], voiceover, platforms, post}."""
    ids = params.get("found_ids") or ([params["found_id"]] if params.get("found_id") else [])
    if not ids:
        raise ValueError("no found clips to remix")
    made = remix_many(ids, emit=emit, cancelled=cancelled, voiceover=params.get("voiceover"),
                      platforms=params.get("platforms"), post=bool(params.get("post")))
    emit(level="success", stage="remix", message=f"{len(made)} remix(es) ready", progress=1.0)
    return {"remixed": len(made), "clips": [m["clip_id"] for m in made]}
