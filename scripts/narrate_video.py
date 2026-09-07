#!/usr/bin/env python3
"""narrate_video.py — add a free AI voiceover to a screen recording.

Uses Microsoft **edge-tts** neural voices (free, no API key) + the ffmpeg
binary bundled by imageio-ffmpeg. Nothing else required.

Two modes
---------
place  (default)  You already recorded (e.g. OBS, silent). Give a *cue script*
                  whose lines are timestamped to the recording; each line is
                  spoken starting at that timestamp and the whole track is
                  muxed onto the video **losslessly** (video is copied, never
                  re-encoded — fast, no quality loss).

guide             You have NOT recorded yet. The whole script is read as one
                  continuous voiceover MP3 and a cue sheet is printed showing
                  when each line lands. Play it in earbuds, screen-record while
                  listening, and your clicks stay in sync. Then overlay the MP3
                  (`place` with everything at 0:00, or just add it in your editor).

Cue script format (UTF-8 .txt)
------------------------------
    # lines starting with # are comments
    [0:00] Meet Workout Studio — your whole training life in one offline file.
    [0:06] Here's the weekly split. Tap any day to build it.
    [0:14] Every exercise links to a real demo video, so form is never a guess.
    a line with no [timestamp] continues the previous cue.

Timestamps accept  [SS]  |  [M:SS]  |  [H:MM:SS]  with optional decimals.

Examples
--------
    python narrate_video.py --list-voices
    python narrate_video.py guide  --script vo.txt --voice en-US-JennyNeural --out voiceover.mp3
    python narrate_video.py place  --video demo.mp4 --script vo.txt --out demo_final.mp4
    python narrate_video.py place  --video demo.mp4 --script vo.txt --captions --out demo_final.mp4
"""
from __future__ import annotations

import argparse
import asyncio
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Windows consoles default to cp1252 and crash on ✅/▶/·; force UTF-8 output.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 — older Pythons / redirected streams
        pass

try:
    import edge_tts
except Exception as exc:  # noqa: BLE001
    sys.exit(f"edge-tts is not importable ({exc}).\n"
             f"Install with:  python -m pip install edge-tts")

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception as exc:  # noqa: BLE001
    sys.exit(f"imageio-ffmpeg is not importable ({exc}).\n"
             f"Install with:  python -m pip install imageio-ffmpeg")


# ── a few good, tested voices (there are hundreds; --list-voices for all) ──
SUGGESTED_VOICES = [
    ("en-US-JennyNeural",        "US · female · warm, great for product demos"),
    ("en-US-AriaNeural",         "US · female · friendly, upbeat"),
    ("en-US-GuyNeural",          "US · male · clear, confident"),
    ("en-US-ChristopherNeural",  "US · male · deep narrator"),
    ("en-US-AndrewNeural",       "US · male · natural, conversational"),
    ("en-US-EmmaNeural",         "US · female · natural, conversational"),
    ("en-GB-SoniaNeural",        "UK · female · polished"),
    ("en-GB-RyanNeural",         "UK · male · polished"),
    ("en-AU-NatashaNeural",      "AU · female · bright"),
]
DEFAULT_VOICE = "en-US-JennyNeural"


# ── ffmpeg helpers (modeled on the studio's proven app/services/ffmpeg.py) ─
def _ff(args: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-y", *args],
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-1800:]
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    return proc


def media_duration(path: str) -> float:
    """Best-effort media length in seconds (ffmpeg stderr parse)."""
    try:
        proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path],
                              capture_output=True, text=True, timeout=120)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr or "")
        if m:
            h, mm, ss = m.groups()
            return int(h) * 3600 + int(mm) * 60 + float(ss)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def tighten(src: str, out: str, *, tail: float = 0.20) -> str:
    """Trim edge-TTS's long trailing pause, leave a short uniform tail so lines
    don't stack up dead air. Word START times are untouched, so sync is kept."""
    af = ("areverse,silenceremove=start_periods=1:start_threshold=-45dB:"
          "start_silence=0.12:detection=peak,areverse,"
          f"apad=pad_dur={max(0.0, tail):.3f}")
    _ff(["-i", src, "-af", af, "-c:a", "aac", "-b:a", "192k", out])
    return out


# ── edge-tts synthesis ────────────────────────────────────────────────────
@dataclass
class Cue:
    start: float               # seconds into the video where this line begins
    text: str
    audio: str = ""            # path to synthesized clip
    dur: float = 0.0           # measured clip duration
    words: list = field(default_factory=list)   # [(word, s, e), ...] rel. to clip


async def _synth_one(text: str, out_path: str, *, voice: str,
                     rate: str, pitch: str) -> list[tuple[str, float, float]]:
    """Synthesize one line to mp3, return real per-word marks (word, start, end)."""
    comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch,
                                boundary="WordBoundary")
    audio = bytearray()
    marks: list[tuple[str, float, float]] = []
    async for chunk in comm.stream():
        t = chunk.get("type")
        if t == "audio":
            data = chunk.get("data")
            if data:
                audio.extend(data)
        elif t == "WordBoundary":
            off = float(chunk.get("offset", 0)) / 1e7
            dur = float(chunk.get("duration", 0)) / 1e7
            marks.append((chunk.get("text", "") or "", off, off + dur))
    if not audio:
        raise RuntimeError("edge-tts returned no audio (check internet / voice name)")
    Path(out_path).write_bytes(bytes(audio))
    return marks


def synth_cues(cues: list[Cue], workdir: Path, *, voice: str, rate: str,
               pitch: str, tighten_clips: bool = True) -> None:
    """Fill each cue's .audio / .dur / .words in place."""
    async def _all():
        for i, c in enumerate(cues):
            raw = str(workdir / f"cue_{i:03d}.mp3")
            print(f"  · voicing cue {i+1}/{len(cues)}  \"{c.text[:56]}{'…' if len(c.text) > 56 else ''}\"")
            c.words = await _synth_one(c.text, raw, voice=voice, rate=rate, pitch=pitch)
            final = raw
            if tighten_clips:
                tp = str(workdir / f"cue_{i:03d}_t.m4a")
                try:
                    tighten(raw, tp)
                    final = tp
                except Exception:  # noqa: BLE001 — tightening is best-effort
                    final = raw
            c.audio = final
            c.dur = media_duration(final) or (c.words[-1][2] if c.words else 0.0)
    asyncio.run(_all())


# ── cue-script parsing ─────────────────────────────────────────────────────
_TS = re.compile(r"^\s*\[\s*([0-9:.]+)\s*\]\s*(.*)$")


def _parse_ts(s: str) -> float:
    parts = s.split(":")
    parts = [float(p) for p in parts]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    raise ValueError(f"bad timestamp: {s}")


def parse_script(path: str) -> list[Cue]:
    cues: list[Cue] = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _TS.match(line)
        if m:
            start = _parse_ts(m.group(1))
            text = m.group(2).strip()
            if text:
                cues.append(Cue(start=start, text=text))
        else:
            # continuation of the previous cue
            if cues:
                cues[-1].text = (cues[-1].text + " " + line.strip()).strip()
            else:
                cues.append(Cue(start=0.0, text=line.strip()))
    if not cues:
        sys.exit("No cues found in script. Add lines like:  [0:06] Your text here.")
    cues.sort(key=lambda c: c.start)
    return cues


# ── captions (.ass) ────────────────────────────────────────────────────────
def _ass_time(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600); t -= h * 3600
    m = int(t // 60);   t -= m * 60
    return f"{h}:{m:02d}:{t:05.2f}"


def build_ass(cues: list[Cue], out: str, *, w: int = 1920, h: int = 1080) -> str:
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 2\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Sub,Arial,52,&H00FFFFFF,&H000000FF,&H00202020,&H90000000,"
        "-1,0,0,0,100,100,0,0,1,3,2,2,90,90,70,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for i, c in enumerate(cues):
        end = c.start + (c.dur or 2.5)
        nxt = cues[i + 1].start if i + 1 < len(cues) else None
        if nxt is not None:
            end = min(end, nxt - 0.05)
        end = max(end, c.start + 0.6)
        txt = c.text.replace("\n", " ").replace("{", "(").replace("}", ")")
        lines.append(f"Dialogue: 0,{_ass_time(c.start)},{_ass_time(end)},Sub,,0,0,0,,{txt}")
    Path(out).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return out


def burn_ass(video: str, ass_path: str, out: str) -> str:
    p = str(Path(ass_path).resolve()).replace("\\", "/").replace(":", "\\:")
    _ff(["-i", video, "-vf", f"subtitles='{p}'", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "copy", out])
    return out


# ── the two modes ──────────────────────────────────────────────────────────
def place_cues_on_video(video: str, cues: list[Cue], *, voice: str, rate: str,
                        pitch: str, out: str, captions: bool = False,
                        keep_audio: bool = False, replace_audio: bool = False) -> str:
    """Synthesize every cue, place it at its timestamp, and produce the final mp4.
    Shared by `place` (cues from a script) and `revoice` (cues from transcription).

    replace_audio=True drops the video's own audio (dubbing). keep_audio=True keeps
    it *under* the VO (e.g. app click sounds). Video is copied, never re-encoded."""
    vdur = media_duration(video)
    if vdur <= 0:
        sys.exit(f"Could not read video duration for: {video}")

    with tempfile.TemporaryDirectory(prefix="narr_") as td:
        wd = Path(td)
        synth_cues(cues, wd, voice=voice, rate=rate, pitch=pitch)

        # overrun sanity check: does a line run past where the next line starts?
        for i in range(len(cues) - 1):
            end = cues[i].start + cues[i].dur
            if end > cues[i + 1].start + 0.05:
                over = end - cues[i + 1].start
                print(f"  ⚠ cue {i+1} at {cues[i].start:.1f}s runs ~{over:.1f}s into "
                      f"cue {i+2}. Give it more room or trim the sentence.")
        last_end = cues[-1].start + cues[-1].dur
        if last_end > vdur + 0.3:
            print(f"  ⚠ narration ends at {last_end:.1f}s but the video is only "
                  f"{vdur:.1f}s — the tail will be cut. Record a little longer.")

        # one ffmpeg pass: delay every clip to its timestamp, mix, mux over video.
        # keep original audio only if explicitly asked AND not replacing it.
        keep_orig = keep_audio and not replace_audio
        inputs: list[str] = ["-i", video]
        for c in cues:
            inputs += ["-i", c.audio]
        parts, labels = [], []
        for i, c in enumerate(cues):
            ms = int(round(c.start * 1000))
            parts.append(f"[{i+1}:a]adelay={ms}|{ms}[d{i}]")
            labels.append(f"[d{i}]")
        n_mix = len(cues) + (1 if keep_orig else 0)
        src = ("[0:a]" + "".join(labels)) if keep_orig else "".join(labels)
        filt = ";".join(parts) + f";{src}amix=inputs={n_mix}:duration=first:normalize=0[a]"

        muxed = out
        if captions:
            muxed = str(wd / "muxed.mp4")

        _ff([*inputs, "-filter_complex", filt, "-map", "0:v:0", "-map", "[a]",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
             "-movflags", "+faststart", "-t", f"{vdur:.3f}", muxed])

        if captions:
            ass = str(wd / "subs.ass")
            build_ass(cues, ass)
            print("  · burning captions…")
            burn_ass(muxed, ass, out)

    print(f"\n✅ Done → {out}")
    print("   AI voice placed at each cue's timestamp; video copied untouched"
          + (" (captions burned in)." if captions else "."))
    return out


def do_place(args) -> None:
    vdur = media_duration(args.video)
    if vdur <= 0:
        sys.exit(f"Could not read video duration for: {args.video}")
    cues = parse_script(args.script)
    print(f"▶ video: {args.video}  ({vdur:.1f}s)   |   {len(cues)} narration cue(s)")
    out = args.out or str(Path(args.video).with_name(Path(args.video).stem + "_narrated.mp4"))
    place_cues_on_video(args.video, cues, voice=args.voice, rate=args.rate,
                        pitch=args.pitch, out=out, captions=args.captions,
                        keep_audio=args.keep_audio)


# ── revoice: transcribe your rough narration → AI voice, same timing ───────
def transcribe_to_cues(video: str, *, model_size: str = "base",
                       min_gap: float = 0.0) -> list[Cue]:
    """Transcribe a video's spoken audio with faster-whisper (same config the
    studio uses: base / cpu / int8, word timestamps) and return one Cue per
    spoken segment, anchored to the moment you STARTED saying it."""
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"faster-whisper not importable ({exc}).\n"
                 f"Install with:  python -m pip install faster-whisper")
    print(f"  · loading whisper '{model_size}' (first run downloads the model)…")
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    print("  · transcribing your narration (word timings)…")
    segments, info = model.transcribe(video, word_timestamps=True)
    cues: list[Cue] = []
    for seg in segments:
        text = (seg.text or "").strip()
        if not text:
            continue
        cues.append(Cue(start=float(seg.start or 0.0), text=text))
        print(f"    [{int(seg.start)//60}:{int(seg.start)%60:02d}] {text[:70]}")
    if not cues:
        sys.exit("Whisper found no speech in the video. Did you talk while recording?")
    return cues


def write_script(cues: list[Cue], path: str) -> str:
    lines = ["# Auto-transcribed cue script — edit the wording freely, keep the",
             "# [timestamps] (they anchor each line to your on-screen action).", ""]
    for c in cues:
        mm, ss = divmod(int(round(c.start)), 60)
        lines.append(f"[{mm}:{ss:02d}] {c.text}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def do_revoice(args) -> None:
    vdur = media_duration(args.video)
    if vdur <= 0:
        sys.exit(f"Could not read video duration for: {args.video}")
    print(f"▶ revoice: {args.video}  ({vdur:.1f}s)")
    cues = transcribe_to_cues(args.video, model_size=args.model)

    script_path = args.save_script or str(
        Path(args.video).with_name(Path(args.video).stem + "_script.txt"))
    write_script(cues, script_path)
    print(f"\n📝 Transcript saved → {script_path}")

    if args.script_only:
        print("   (--script-only) Edit the wording, then run:\n"
              f"   python narrate_video.py place --video \"{args.video}\" "
              f"--script \"{script_path}\" --voice {args.voice} --out final.mp4")
        return

    print("   Re-voicing it now in the AI voice (edit the script + re-run `place` "
          "anytime to tweak wording).")
    out = args.out or str(Path(args.video).with_name(Path(args.video).stem + "_revoiced.mp4"))
    place_cues_on_video(args.video, cues, voice=args.voice, rate=args.rate,
                        pitch=args.pitch, out=out, captions=args.captions,
                        replace_audio=True)


def do_guide(args) -> None:
    cues = parse_script(args.script)
    # ignore given timestamps; read continuously with a small gap between lines.
    print(f"▶ guide voiceover: {len(cues)} line(s), voice {args.voice}")
    with tempfile.TemporaryDirectory(prefix="guide_") as td:
        wd = Path(td)
        synth_cues(cues, wd, voice=args.voice, rate=args.rate, pitch=args.pitch)
        gap = float(args.gap)
        # recompute real running start of each line & concat
        clips: list[str] = []
        cursor = 0.0
        sheet: list[tuple[float, str]] = []
        for c in cues:
            sheet.append((cursor, c.text))
            clips.append(c.audio)
            cursor += c.dur + gap
        out = args.out or "voiceover.mp3"
        # concat via filter (re-encode to one clean mp3)
        inputs: list[str] = []
        for cpath in clips:
            inputs += ["-i", cpath]
        if len(clips) == 1:
            _ff(["-i", clips[0], "-c:a", "libmp3lame", "-q:a", "3", out])
        else:
            # insert silence gaps by padding each clip's tail already (tighten tail);
            # extra gap via adelay-free simple concat is fine since tail≈0.2s. For a
            # bigger gap, pad here:
            pads = []
            labels = []
            for i in range(len(clips)):
                pads.append(f"[{i}:a]apad=pad_dur={gap:.3f}[p{i}]")
                labels.append(f"[p{i}]")
            filt = ";".join(pads) + ";" + "".join(labels) + f"concat=n={len(clips)}:v=0:a=1[a]"
            _ff([*inputs, "-filter_complex", filt, "-map", "[a]",
                 "-c:a", "libmp3lame", "-q:a", "3", out])
    total = sheet[-1][0] + (cues[-1].dur if cues else 0)
    print(f"\n✅ Voiceover → {out}   (~{total:.0f}s total)\n")
    print("── CUE SHEET (record your screen while listening; hit each mark) ──")
    for t, text in sheet:
        mm, ss = divmod(int(round(t)), 60)
        print(f"  {mm:d}:{ss:02d}  {text}")
    print("\nTip: open the mp3 in one earbud, hit Record in OBS, and click through")
    print("the app as you hear each line. Then overlay this mp3 in your editor")
    print("(or run:  narrate_video.py place --video your.mp4 --script <one [0:00] line>).")


def list_voices() -> None:
    print("Suggested voices (pass with --voice):\n")
    for name, desc in SUGGESTED_VOICES:
        print(f"  {name:<26} {desc}")
    print("\nFull catalogue (hundreds, all languages):")
    try:
        raw = asyncio.run(edge_tts.list_voices())
        en = [v for v in raw if str(v.get("Locale", "")).startswith("en")]
        for v in sorted(en, key=lambda x: x.get("ShortName", "")):
            print(f"  {v.get('ShortName',''):<26} {v.get('Gender',''):<7} {v.get('Locale','')}")
        print(f"\n  …and {len(raw) - len(en)} more in other languages "
              f"(run edge-tts --list-voices for every locale).")
    except Exception as exc:  # noqa: BLE001
        print(f"  (could not fetch live list: {exc})")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Add a free AI voiceover (edge-tts) to a screen recording.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = ap.add_subparsers(dest="mode")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--script", help="cue-script .txt (see header for format)")
    common.add_argument("--voice", default=DEFAULT_VOICE, help=f"edge-tts voice (default {DEFAULT_VOICE})")
    common.add_argument("--rate", default="+0%", help="speaking rate, e.g. -8%% slower, +10%% faster")
    common.add_argument("--pitch", default="+0Hz", help="pitch, e.g. -2Hz, +3Hz")
    common.add_argument("--out", help="output path")

    p = sub.add_parser("place", parents=[common], help="place cues onto an existing video")
    p.add_argument("--video", required=True, help="the silent screen recording")
    p.add_argument("--captions", action="store_true", help="also burn subtitles")
    p.add_argument("--keep-audio", action="store_true", help="keep the video's original audio under the VO")

    g = sub.add_parser("guide", parents=[common], help="make a voiceover + cue sheet to record against")
    g.add_argument("--gap", default="0.45", help="silence between lines, seconds (default 0.45)")

    r = sub.add_parser("revoice", parents=[common],
                       help="you talked through the demo → swap your voice for the AI voice, same timing")
    r.add_argument("--video", required=True, help="the recording WITH your rough narration")
    r.add_argument("--model", default="base",
                   help="whisper model: tiny|base|small|medium (bigger = more accurate, slower)")
    r.add_argument("--captions", action="store_true", help="also burn subtitles")
    r.add_argument("--script-only", action="store_true",
                   help="just transcribe to an editable script and stop (don't voice yet)")
    r.add_argument("--save-script", help="where to write the transcribed cue script")

    ap.add_argument("--list-voices", action="store_true", help="print voices and exit")

    args = ap.parse_args()
    if args.list_voices:
        list_voices(); return
    if args.mode == "place":
        if not args.script:
            sys.exit("place mode needs --script")
        do_place(args)
    elif args.mode == "guide":
        if not args.script:
            sys.exit("guide mode needs --script")
        do_guide(args)
    elif args.mode == "revoice":
        do_revoice(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
