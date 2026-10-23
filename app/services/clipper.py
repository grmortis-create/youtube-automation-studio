"""Auto + manual short-form CLIP CUTTER.

Turns any source video (a studio-rendered long video OR an imported Google-Flow /
uploaded clip) into platform-ready vertical shorts.

AUTO cutter: score candidate windows on a 0-100 "clip-worthiness" scale from the
signals we can extract locally — word timings (studio videos already have them),
audio RMS energy, scene changes and silence gaps — then greedily pick the top-N
non-overlapping windows that OPEN on a strong hook and END on a clean boundary.
(Recipe: hook-gated weighted sum, endpoints snapped to sentence/scene/silence.)

MANUAL editor: the UI can freely nudge each clip's in/out points; render_clip()
cuts exactly that window, reframes to 9:16 / 1:1 / 16:9 (whole frame, blurred fill —
no crop), and burns word-synced karaoke captions inside the platform safe-zone.

Everything here is ffmpeg + our existing subtitles engine — no paid API, no heavy
ML required. (Imported clips with no transcript still get energy/scene-based cuts;
captions are added only when word timings are available, or optionally via
faster-whisper when installed and settings['clip_whisper'] is on.)
"""
from __future__ import annotations

import bisect
import re
import shutil
import subprocess
from pathlib import Path

from sqlmodel import select

from ..config import CLIPS_DIR, VOICES_DIR, settings
from ..db import session_scope
from ..models import Clip, Script, Video
from . import ffmpeg, subtitles

FFMPEG = ffmpeg.FFMPEG

# ── lexicons (talking-head hook / cta / filler signals) ────────────────────
HOOK_WORDS = {"why", "how", "secret", "never", "stop", "mistake", "truth", "imagine",
              "nobody", "everyone", "warning", "biggest", "best", "worst", "new",
              "first", "most", "proof", "reason", "because", "shocking", "insane",
              "crazy", "wrong", "avoid", "hack", "trick", "surprising"}
CTA_WORDS = {"subscribe", "follow", "comment", "share", "link", "bio", "channel",
             "notification", "bell", "smash"}
FILLER_WORDS = {"um", "uh", "erm", "uhh", "umm", "hmm"}

# scoring weights (Research recipe — tune on real performance data later)
W = {"hook": 0.28, "energy": 0.14, "emphasis": 0.10, "keyword": 0.16,
     "selfcontained": 0.12, "completeness": 0.08, "boundary": 0.12}
HOOK_GATE = 0.35        # clips that don't open strong get capped
CTA_PENALTY = 0.15
MIN_GAP = 2.5           # seconds between chosen clips
SNAP_TOL = 0.5         # endpoint snap tolerance


# ══════════════════════════════════════════════════════════════════════════
# signal extraction (all local, best-effort — never raise)
# ══════════════════════════════════════════════════════════════════════════
def _energy_series(path: str, hop: float = 0.2):
    """z-scored RMS energy every `hop` seconds. Returns (times[], z[], hop)."""
    try:
        proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-ac", "1",
                               "-ar", "8000", "-f", "s16le", "-"],
                              capture_output=True, timeout=420)
        raw = proc.stdout or b""
    except Exception:
        return [], [], hop
    try:
        import numpy as np
        a = np.frombuffer(raw, dtype="<i2").astype("float32")
        sr, win = 8000, max(1, int(8000 * hop))
        n = len(a) // win
        if n <= 0:
            return [], [], hop
        a = a[: n * win].reshape(n, win)
        rms = np.sqrt((a * a).mean(axis=1) + 1e-6)
        z = (rms - rms.mean()) / (rms.std() or 1.0)
        times = [i * hop for i in range(n)]
        return times, z.tolist(), hop
    except Exception:
        # pure-python fallback
        import array
        data = array.array("h")
        try:
            data.frombytes(raw)
        except Exception:
            return [], [], hop
        sr, win = 8000, max(1, int(8000 * hop))
        times, vals = [], []
        for i in range(0, len(data) - win, win):
            chunk = data[i:i + win]
            rms = (sum(x * x for x in chunk) / len(chunk)) ** 0.5
            times.append(i / sr)
            vals.append(rms)
        if not vals:
            return [], [], hop
        mean = sum(vals) / len(vals)
        std = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5 or 1.0
        return times, [(v - mean) / std for v in vals], hop


def _scene_cuts(path: str, threshold: float = 0.4) -> list[float]:
    try:
        proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-filter_complex",
                               f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"],
                              capture_output=True, text=True, timeout=900)
        cuts = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", proc.stderr or "")]
        return sorted(set(cuts))
    except Exception:
        return []


def _silences(path: str, noise_db: int = -30, min_d: float = 0.3) -> list[tuple[float, float]]:
    try:
        proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path, "-af",
                               f"silencedetect=noise={noise_db}dB:d={min_d}", "-f", "null", "-"],
                              capture_output=True, text=True, timeout=900)
        st = proc.stderr or ""
        starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[0-9.]+)", st)]
        ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", st)]
        return list(zip(starts, ends))
    except Exception:
        return []


def _abs_words(video_id: int | None) -> list[dict]:
    """Reconstruct the whole-video word timeline (absolute seconds) from the saved
    Script sections + the per-section narration durations. [] if unavailable."""
    if not video_id:
        return []
    with session_scope() as s:
        row = s.exec(select(Script).where(Script.video_id == video_id)
                     .order_by(Script.id.desc())).first()
        secs = [dict(x) for x in (row.sections or [])] if row else []
    if not secs:
        return []
    vdir = VOICES_DIR / f"video_{video_id}"
    tail = float(settings.get("section_tail", 0.16))
    out: list[dict] = []
    offset = 0.0
    for i, sec in enumerate(secs):
        audio = None
        for c in (vdir / f"sec_{i:03d}_t.m4a", vdir / f"sec_{i:03d}.mp3", vdir / f"line_{i:03d}.mp3"):
            if c.exists():
                audio = str(c)
                break
        dur = ffmpeg.media_duration(audio) if audio else float(sec.get("seconds", 0) or 0)
        for w in (sec.get("words") or []):
            txt = str(w.get("word", "")).strip()
            if not txt:
                continue
            ws = float(w.get("start", 0.0))
            we = float(w.get("end", ws))
            out.append({"word": txt, "start": offset + ws, "end": offset + we})
        offset += (dur or 0.0) + tail
    return out


def _whisper_words(path: str, *, force: bool = False) -> list[dict]:
    """Word-level timings for ``path`` via the shared transcriber (GPU when the
    card answers, cached per file). Used to caption imported clips and studio
    clips whose timings weren't persisted. Returns [] if transcription fails.
    ``force`` bypasses the clip_whisper setting (render always wants captions)."""
    if not force and not settings.get("clip_whisper", True):
        return []
    try:
        from . import transcribe
        return [{"word": w["word"], "start": w["start"], "end": w["end"]}
                for w in transcribe.transcribe(path).get("words", [])]
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════════════════
# candidate windows + scoring
# ══════════════════════════════════════════════════════════════════════════
def _sentences(words: list[dict]) -> list[dict]:
    if not words:
        return []
    sents, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        gap = (words[i + 1]["start"] - w["end"]) if i + 1 < len(words) else 99
        if w["word"].endswith((".", "!", "?")) or gap > 0.6:
            sents.append({"start": cur[0]["start"], "end": cur[-1]["end"],
                          "words": cur, "text": " ".join(x["word"] for x in cur)})
            cur = []
    if cur:
        sents.append({"start": cur[0]["start"], "end": cur[-1]["end"],
                      "words": cur, "text": " ".join(x["word"] for x in cur)})
    return sents


def _pseudo_sentences(total: float, silences: list[tuple[float, float]]) -> list[dict]:
    pts = [0.0]
    for st, en in silences:
        if 0 < st < total:
            pts.append((st + en) / 2 if en > st else st)
    pts.append(total)
    pts = sorted(set(round(p, 2) for p in pts if 0 <= p <= total))
    return [{"start": pts[i], "end": pts[i + 1], "words": [], "text": ""}
            for i in range(len(pts) - 1) if pts[i + 1] - pts[i] > 0.4]


class _Signals:
    """Precomputed, O(1)-queryable signals for fast candidate scoring."""

    def __init__(self, times, z, hop, scene_cuts, silences):
        self.hop = hop
        self.times = times
        self.z = z
        # prefix sums of z for O(1) window means
        self.pref = [0.0]
        for v in z:
            self.pref.append(self.pref[-1] + v)
        # emphasis peaks: local maxima with z>1
        self.peaks = []
        for i in range(1, len(z) - 1):
            if z[i] > 1.0 and z[i] >= z[i - 1] and z[i] >= z[i + 1]:
                self.peaks.append(times[i])
        self.scene_cuts = scene_cuts
        self.sil_edges = sorted({round(x, 2) for pair in silences for x in pair})

    def _idx(self, t):
        return max(0, min(len(self.z), int(round(t / self.hop)))) if self.hop else 0

    def energy_mean(self, a, b):
        if not self.z:
            return 0.0
        ia, ib = self._idx(a), self._idx(b)
        if ib <= ia:
            return 0.0
        return (self.pref[ib] - self.pref[ia]) / (ib - ia)

    def peaks_in(self, a, b):
        return bisect.bisect_left(self.peaks, b) - bisect.bisect_left(self.peaks, a)

    def near_cut(self, t):
        best = min((abs(t - c) for c in self.scene_cuts), default=99)
        return 1.0 if best <= SNAP_TOL else 0.0

    def near_silence(self, t):
        best = min((abs(t - c) for c in self.sil_edges), default=99)
        return 1.0 if best <= SNAP_TOL else 0.0


def _hook_score(head_words: list[dict], starts_sentence: bool, peak_in_head: float) -> float:
    if not head_words:
        return 0.55 * (1.0 if starts_sentence else 0.4) + 0.45 * peak_in_head
    text = " ".join(w["word"].lower() for w in head_words)
    hit = 0.0
    if "?" in text:
        hit += 0.5
    if re.search(r"\d", text):
        hit += 0.35
    if any(w.strip(".,!?").lower() in HOOK_WORDS for w in text.split()):
        hit += 0.5
    if any(len(w) > 4 and w.lower().endswith("est") for w in text.split()):
        hit += 0.3
    lexical = min(1.0, hit)
    return min(1.0, 0.5 * lexical + 0.3 * (1.0 if starts_sentence else 0.4) + 0.2 * peak_in_head)


def _keyword_score(toks: list[dict]) -> float:
    if not toks:
        return 0.5
    n = len(toks)
    subst = 0
    for w in toks:
        t = w["word"].strip(".,!?").lower()
        if re.search(r"\d", t) or len(t) > 6 or t in HOOK_WORDS:
            subst += 1
    return min(1.0, (subst / max(1, n)) * 2.2)


def _gauss(x, mu, sigma):
    return 2.718281828 ** (-((x - mu) ** 2) / (2 * sigma * sigma))


def _score_window(a: float, b: float, words: list[dict], sig: _Signals,
                  ideal: float, has_words: bool):
    dur = b - a
    toks = [w for w in words if a <= w["start"] < b] if has_words else []
    head = [w for w in toks if w["start"] < a + 3.0]
    starts_sentence = bool(toks) and abs(toks[0]["start"] - a) < 0.15
    peak_head = 1.0 if sig.peaks_in(a, min(b, a + 3.0)) else 0.0

    hook = _hook_score(head, starts_sentence, peak_head)
    e = sig.energy_mean(a, b)
    energy = max(0.0, min(1.0, (e + 1.5) / 3.0))            # z in [-1.5,1.5] -> [0,1]
    emphasis = min(1.0, sig.peaks_in(a, b) / max(1.0, dur / 10.0))
    keyword = _keyword_score(toks)
    if toks:
        ends_clean = toks[-1]["word"].endswith((".", "!", "?"))
        selfcont = 1.0 if (starts_sentence and ends_clean) else 0.5
    else:
        selfcont = 0.6
    completeness = _gauss(dur, ideal, 12.0)
    boundary = 0.5 * max(sig.near_cut(a), sig.near_silence(a)) + \
        0.5 * max(sig.near_cut(b), sig.near_silence(b))

    cta_pen = CTA_PENALTY if any(
        w["word"].strip(".,!?").lower() in CTA_WORDS
        for w in toks if w["start"] < b - 3.0) else 0.0

    raw = (W["hook"] * hook + W["energy"] * energy + W["emphasis"] * emphasis +
           W["keyword"] * keyword + W["selfcontained"] * selfcont +
           W["completeness"] * completeness + W["boundary"] * boundary) - cta_pen
    if hook < HOOK_GATE:
        raw *= 0.6
    score = round(100 * max(0.0, min(1.0, raw)))
    return score, {"hook": round(hook, 2), "energy": round(energy, 2),
                   "emphasis": round(emphasis, 2), "keyword": round(keyword, 2),
                   "selfcontained": round(selfcont, 2), "boundary": round(boundary, 2)}


def _snap(t: float, anchors: list[float]) -> float:
    if not anchors:
        return t
    best = min(anchors, key=lambda x: abs(x - t))
    return best if abs(best - t) <= SNAP_TOL else t


def _hook_text(a: float, b: float, words: list[dict]) -> str:
    head = [w["word"] for w in words if a <= w["start"] < min(b, a + 4.0)]
    return " ".join(head[:9]).strip() if head else ""


# ══════════════════════════════════════════════════════════════════════════
# public: suggest (auto-cut) + render + import
# ══════════════════════════════════════════════════════════════════════════
def _video_path(video_id: int | None) -> str | None:
    if not video_id:
        return None
    with session_scope() as s:
        v = s.get(Video, video_id)
        return v.video_path if v else None


def suggest_clips(*, video_id: int | None = None, source_path: str | None = None,
                  count: int | None = None, target: float | None = None,
                  aspect: str | None = None, persist: bool = True) -> list[dict]:
    """Auto-cut: return (and by default persist as Clip rows) the top-N candidate
    short windows, each with a 0-100 score + reason breakdown."""
    src = source_path or _video_path(video_id)
    if not src or not Path(src).exists():
        raise ValueError("no source video to clip")
    total = ffmpeg.media_duration(src)
    mins = float(settings.get("clip_min_seconds", 12))
    maxs = min(float(settings.get("clip_max_seconds", 60)), max(mins + 1, total))
    ideal = float(target or settings.get("clip_target_seconds", 30))
    count = int(count or settings.get("auto_clip_count", 5))
    aspect = aspect or settings.get("clip_aspect", "9:16")

    words = _abs_words(video_id) or _whisper_words(src)
    times, z, hop = _energy_series(src)
    scene_cuts = _scene_cuts(src)
    silences = _silences(src)
    sig = _Signals(times, z, hop, scene_cuts, silences)
    sents = _sentences(words) if words else _pseudo_sentences(total, silences)
    if not sents:  # last-resort: fixed windows across the video
        step = ideal
        sents = [{"start": t, "end": min(total, t + step), "words": [], "text": ""}
                 for t in _frange(0, max(0.1, total - mins), step)]

    starts = [s["start"] for s in sents]
    ends = [s["end"] for s in sents]
    has_words = bool(words)

    # candidate windows: each sentence-start extended to each later sentence-end
    scored: list[tuple] = []
    for i, s0 in enumerate(sents):
        a = s0["start"]
        for j in range(i, len(sents)):
            b = sents[j]["end"]
            d = b - a
            if d < mins:
                continue
            if d > maxs:
                break
            sc, parts = _score_window(a, b, words, sig, ideal, has_words)
            scored.append((sc, a, b, parts))
    scored.sort(key=lambda x: x[0], reverse=True)

    # greedy non-overlapping top-N
    chosen: list[tuple] = []
    snap_anchors = sorted(set(starts + ends + scene_cuts + sig.sil_edges))
    for sc, a, b, parts in scored:
        a2 = max(0.0, _snap(a, snap_anchors))
        b2 = min(total, _snap(b, snap_anchors))
        if b2 - a2 < mins:
            continue
        if any(not (b2 <= ca - MIN_GAP or a2 >= cb + MIN_GAP) for _, ca, cb, _ in chosen):
            continue
        chosen.append((sc, a2, b2, parts))
        if len(chosen) >= count:
            break
    chosen.sort(key=lambda x: x[1])  # chronological for the UI

    results = []
    for sc, a, b, parts in chosen:
        cwords = ([{"word": w["word"], "start": round(w["start"] - a, 3),
                    "end": round(w["end"] - a, 3)} for w in words if a <= w["start"] < b]
                  if has_words else [])
        hook = _hook_text(a, b, words)
        results.append({"source_video_id": video_id, "source_path": src,
                        "origin": "studio" if video_id else "import",
                        "start_sec": round(a, 2), "end_sec": round(b, 2),
                        "score": sc, "aspect": aspect, "auto": True,
                        "title": (hook[:70] or f"Clip @ {int(a)}s"),
                        "caption": hook, "hashtags": [], "words": cwords,
                        "reason": parts})
    if persist:
        results = _persist_clips(results)
    return results


def _frange(a, b, step):
    out, t = [], a
    while t < b:
        out.append(round(t, 2))
        t += step
    return out


def _persist_clips(proposals: list[dict]) -> list[dict]:
    out = []
    with session_scope() as s:
        for p in proposals:
            c = Clip(source_video_id=p.get("source_video_id"), source_path=p["source_path"],
                     origin=p.get("origin", "studio"), title=p["title"], caption=p["caption"],
                     hashtags=p.get("hashtags", []), start_sec=p["start_sec"], end_sec=p["end_sec"],
                     aspect=p["aspect"], score=p["score"], auto=True, status="draft",
                     words=p.get("words", []), options={}, meta={"reason": p.get("reason", {})})
            s.add(c)
            s.flush()
            s.refresh(c)
            d = c.model_dump()
            s.expunge(c)
            out.append(d)
    return out


def _aspect_size(aspect: str) -> tuple[int, int]:
    return {"1:1": (1080, 1080), "16:9": (1920, 1080)}.get(aspect, (1080, 1920))


def _reframe(src: str, out: str, W: int, H: int) -> str:
    """Whole frame fit onto WxH over a blurred fill of itself (no crop)."""
    W, H = ffmpeg._even(W), ffmpeg._even(H)
    filt = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=22:3[bg];"
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    ffmpeg.run(["-i", src, "-filter_complex", filt, "-map", "[v]", "-map", "0:a?",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k", "-shortest", out])
    return out


def _brand_kit() -> dict:
    bk = settings.get("brand_kit", {}) or {}
    return bk if isinstance(bk, dict) else {}


# Classic caption looks → the nearest engine preset (the brand kit may still name
# a classic one).
_CLASSIC_TO_PRESET = {"karaoke": "sweep", "hormozi": "hype", "beast": "punch",
                      "pop": "pop", "clean": "subtle"}


def _smart_preset(opts: dict, bk: dict) -> str:
    want = opts.get("caption_preset") or settings.get("clip_caption_preset") or ""
    if not want:
        want = _CLASSIC_TO_PRESET.get(str(opts.get("caption_style") or bk.get("caption_style") or ""), "pop")
    return want or "pop"


def _render_smart(clip: dict, src: str, start: float, dur: float, out: str, *, emit=None) -> str:
    """Face-tracked framing + the engine's captions (see services/smartclip)."""
    from . import smartclip
    opts = clip.get("options") or {}
    bk = _brand_kit()
    style = opts.get("caption_style") or bk.get("caption_style") or settings.get("clip_caption_style", "karaoke")
    cap_on = bool(opts.get("captions", settings.get("clip_captions", True))) and style != "none"
    default_pacing = "natural" if clip.get("origin") in ("live", "remix") else settings.get("clip_pacing", "tight")
    res = smartclip.render_window(
        src, start, start + dur, out,
        title=(opts.get("heading") or clip.get("title") or ""),
        aspect=clip.get("aspect", "9:16"), layout=opts.get("layout"),
        pacing=opts.get("pacing") or default_pacing,
        caption_preset=_smart_preset(opts, bk), captions=cap_on,
        title_card=opts.get("title_card"), words=opts.get("voice_words"), emit=emit)
    return res.get("output_path") or out


def render_clip(clip_id: int, *, emit=None) -> dict:
    """Cut this clip's [start,end] window, reframe to its aspect, burn captions.

    The smart engine (face-tracked framing, layered captions) renders when it is
    available; the classic blurred-fill path is the fallback, so a render never
    fails just because the engine could not run."""
    with session_scope() as s:
        c = s.get(Clip, clip_id)
        if not c:
            raise ValueError(f"clip {clip_id} not found")
        c.status = "rendering"
        s.add(c)
        clip = c.model_dump()
    src = clip["source_path"] or _video_path(clip["source_video_id"])
    if not src or not Path(src).exists():
        _set_clip(clip_id, status="failed", meta_err="source missing")
        raise ValueError("source video missing")

    wd = CLIPS_DIR / f"clip_{clip_id}"
    wd.mkdir(parents=True, exist_ok=True)
    start = max(0.0, float(clip["start_sec"]))
    dur = max(1.0, float(clip["end_sec"]) - start)
    opts = clip.get("options") or {}
    W, H = _aspect_size(clip.get("aspect", "9:16"))

    from . import smartclip
    if opts.get("engine") != "classic" and smartclip.use_smart():
        out = str(wd / f"clip_{clip_id}_{clip.get('aspect', '9:16').replace(':', 'x')}.mp4")
        try:
            if emit:
                emit(level="info", stage="clip", message=f"Smart render {dur:.1f}s @ {clip.get('aspect')}…")
            out = _render_smart(clip, src, start, dur, out, emit=emit)
            _watermark(out, W, opts, emit=emit)
            secs = round(ffmpeg.media_duration(out), 1)
            _set_clip(clip_id, status="ready", out_path=out, seconds=secs)
            if emit:
                emit(level="success", stage="clip", message=f"Clip ready ({secs}s) → {Path(out).name}")
            return {"clip_id": clip_id, "out_path": out, "seconds": secs, "engine": "smart"}
        except Exception as e:  # noqa: BLE001 — fall back to the classic renderer
            if emit:
                emit(level="warn", stage="clip", message=f"smart render failed, using classic: {e}")

    if emit:
        emit(level="info", stage="clip", message=f"Cutting {dur:.1f}s @ {clip.get('aspect')}…")
    cut = str(wd / "cut.mp4")
    ffmpeg.run(["-i", src, "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", cut])

    reframed = str(wd / "reframed.mp4")
    _reframe(cut, reframed, W, H)

    out = str(wd / f"clip_{clip_id}_{clip.get('aspect', '9:16').replace(':', 'x')}.mp4")
    bk = _brand_kit()
    style = opts.get("caption_style") or bk.get("caption_style") or settings.get("clip_caption_style", "karaoke")
    brand = {"caption_font": opts.get("caption_font") or bk.get("caption_font"),
             "caption_active": opts.get("caption_active") or bk.get("brand_color"),
             "caption_fill": opts.get("caption_fill") or bk.get("caption_fill")}
    if "uppercase" in opts:
        brand["uppercase"] = opts["uppercase"]
    elif "uppercase" in bk:
        brand["uppercase"] = bk["uppercase"]
    cap_on = bool(opts.get("captions", settings.get("clip_captions", True))) and style != "none"
    words = clip.get("words") or []
    if cap_on and not words:                       # no saved timings → transcribe the short cut
        if emit:
            emit(level="info", stage="clip", message="Transcribing clip for captions…")
        words = _whisper_words(cut, force=True)
    if cap_on and words:
        try:
            ass = str(wd / "caps.ass")
            subtitles.build_short_ass(words, clip.get("title") or opts.get("heading", ""),
                                      ass, width=W, height=H, total_dur=dur,
                                      cta=opts.get("cta", ""), captions=True, style=style, brand=brand)
            ffmpeg.burn_ass(reframed, ass, out)
        except Exception as e:  # captions must never sink a render
            if emit:
                emit(level="warn", stage="clip", message=f"captions skipped: {e}")
            shutil.copyfile(reframed, out)
    else:
        shutil.copyfile(reframed, out)

    _watermark(out, W, opts, emit=emit)

    secs = round(ffmpeg.media_duration(out), 1)
    _set_clip(clip_id, status="ready", out_path=out, seconds=secs)
    if emit:
        emit(level="success", stage="clip", message=f"Clip ready ({secs}s) → {Path(out).name}")
    return {"clip_id": clip_id, "out_path": out, "seconds": secs, "engine": "classic"}


def _watermark(out: str, W: int, opts: dict, *, emit=None) -> None:
    """Brand-kit logo watermark, in place (best-effort — never sinks the render)."""
    bk = _brand_kit()
    logo = bk.get("logo_path")
    if not (logo and Path(logo).exists() and opts.get("watermark", bk.get("watermark", False))):
        return
    try:
        import os as _os
        wm = str(Path(out).with_name("wm.mp4"))
        lw = max(48, int(W * 0.16))
        pad = int(W * 0.03)
        ffmpeg.run(["-i", out, "-i", logo, "-filter_complex",
                    f"[1:v]scale={lw}:-1[lg];[0:v][lg]overlay=W-w-{pad}:{pad}[v]",
                    "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-preset", "veryfast",
                    "-crf", "20", "-c:a", "aac", "-b:a", "192k", wm])
        _os.replace(wm, out)
    except Exception as e:  # noqa: BLE001
        if emit:
            emit(level="warn", stage="clip", message=f"watermark skipped: {e}")


def _set_clip(clip_id: int, *, status=None, out_path=None, seconds=None, meta_err=None):
    from datetime import datetime
    with session_scope() as s:
        c = s.get(Clip, clip_id)
        if not c:
            return
        if status:
            c.status = status
        if out_path:
            c.out_path = out_path
        if seconds is not None:
            c.meta = {**(c.meta or {}), "seconds": seconds}
        if meta_err:
            c.meta = {**(c.meta or {}), "error": meta_err}
        c.updated_at = datetime.utcnow()
        s.add(c)


def clip_words(video_id: int | None, start: float, end: float) -> list[dict]:
    """Clip-relative word timings for a window — used when the manual editor moves
    a clip's in/out points so captions re-sync to the new bounds."""
    words = _abs_words(video_id)
    return [{"word": w["word"], "start": round(w["start"] - start, 3),
             "end": round(w["end"] - start, 3)}
            for w in words if start <= w["start"] < end]


def import_source(path: str, *, title: str = "") -> dict:
    """Register an external video file (e.g. a Google-Flow export) as a clip source.
    Returns a light 'source' descriptor the Clip Studio can auto-cut from."""
    p = Path(path)
    if not p.exists():
        raise ValueError("file not found")
    return {"source_path": str(p), "title": title or p.stem,
            "duration": round(ffmpeg.media_duration(str(p)), 1), "origin": "import"}


# ══════════════════════════════════════════════════════════════════════════
# JobType.CLIP handler
# ══════════════════════════════════════════════════════════════════════════
def run_clip_job(job_id: int, params: dict, emit, cancelled) -> dict:
    params = params or {}
    action = params.get("action", "render")

    if action in ("fetch", "smart"):
        # fetch: download a link first; smart: AI moments from a source on disk.
        src = params.get("source_path") or _video_path(params.get("video_id"))
        meta = {}
        if action == "fetch":
            from . import sources
            emit(level="info", stage="download", message="Fetching the video…", progress=0.02)
            got = sources.fetch(params["url"], dest="uploads", emit=emit)
            src = got["path"]
            meta = {"source_url": params["url"]}
            if not params.get("auto", True):
                emit(level="success", stage="download", message="Source ready in the Clip Studio", progress=1.0)
                return {"source_path": src, "info": got["info"]}
        if not src or not Path(src).exists():
            raise ValueError("no source video to clip")
        from . import smartclip
        if not smartclip.available()[0]:
            emit(level="warn", stage="clip", message=f"smart engine unavailable ({smartclip.available()[1]}) — "
                                                     "using the classic finder")
            res = suggest_clips(video_id=params.get("video_id"), source_path=src,
                                count=params.get("count"), aspect=params.get("aspect"))
            return {"clips": [r["id"] for r in res], "count": len(res), "engine": "classic"}
        emit(level="info", stage="clip", message="Finding the best moments…", progress=0.1)
        made = smartclip.auto_clips(
            src, count=params.get("count"), ranges=params.get("ranges"),
            aspect=params.get("aspect") or settings.get("clip_aspect", "9:16"),
            layout=params.get("layout"), pacing=params.get("pacing"),
            caption_preset=params.get("caption_preset"), title_card=params.get("title_card"),
            clip_request=params.get("clip_request"), keyterms=params.get("keyterms"),
            origin="studio" if params.get("video_id") else ("url" if action == "fetch" else "import"),
            source_video_id=params.get("video_id"), meta=meta, emit=emit, cancelled=cancelled)
        emit(level="success", stage="clip",
             message=f"{len(made)} clip(s) ready — best score {max((c['score'] for c in made), default=0):.0f}",
             progress=1.0)
        return {"clips": [c["id"] for c in made], "count": len(made), "engine": "smart",
                "source_path": src}

    if action == "suggest":
        emit(level="info", stage="clip", message="Analysing video for the best moments…",
             progress=0.1)
        res = suggest_clips(video_id=params.get("video_id"),
                            source_path=params.get("source_path"),
                            count=params.get("count"), aspect=params.get("aspect"))
        emit(level="success", stage="clip",
             message=f"Proposed {len(res)} clips (top score {max([r['score'] for r in res], default=0)})",
             progress=1.0)
        return {"clips": [r["id"] for r in res], "count": len(res)}

    # render one or many
    ids = params.get("clip_ids") or ([params["clip_id"]] if params.get("clip_id") else [])
    rendered = []
    for i, cid in enumerate(ids):
        if cancelled():
            break
        emit(level="info", stage="clip", message=f"Rendering clip #{cid} ({i + 1}/{len(ids)})…",
             progress=i / max(1, len(ids)))
        try:
            rendered.append(render_clip(cid, emit=emit))
        except Exception as e:  # noqa: BLE001
            emit(level="warn", stage="clip", message=f"clip {cid} failed: {e}")
    emit(level="success", stage="clip", message=f"Rendered {len(rendered)} clip(s)", progress=1.0)
    return {"rendered": len(rendered), "clips": rendered}
