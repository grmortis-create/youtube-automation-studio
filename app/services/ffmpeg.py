"""ffmpeg rendering engine (uses the static binary bundled by imageio-ffmpeg —
no system install required).

High level: `render_slideshow()` turns a list of (image, duration) sections +
a narration track + optional music + optional .ass captions into a finished mp4.
Lower-level primitives (ken_burns_clip, concat_clips, mix_audio, burn_ass, mux,
to_vertical) are exposed for the Shorts builder and tests.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

_KB_MODES = ("zoom_in", "zoom_out", "pan_right", "pan_left")


class FFmpegError(RuntimeError):
    pass


def run(args: list[str], *, timeout: int = 1800) -> subprocess.CompletedProcess:
    proc = subprocess.run([FFMPEG, "-hide_banner", "-y", *args],
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-1600:]
        raise FFmpegError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    return proc


def _even(n: float) -> int:
    n = int(round(n))
    return n - (n % 2)


def media_duration(path: str) -> float:
    """Best-effort media duration in seconds (mutagen, then ffmpeg stderr parse)."""
    try:
        from mutagen import File as MFile
        mf = MFile(path)
        if mf is not None and getattr(mf, "info", None) and mf.info.length:
            return float(mf.info.length)
    except Exception:
        pass
    try:
        proc = subprocess.run([FFMPEG, "-hide_banner", "-i", path],
                              capture_output=True, text=True, timeout=60)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr or "")
        if m:
            h, mm, ss = m.groups()
            return int(h) * 3600 + int(mm) * 60 + float(ss)
    except Exception:
        pass
    return 0.0


def make_silence(duration: float, out: str, *, sr: int = 44100) -> str:
    run(["-f", "lavfi", "-i", f"anullsrc=channel_layout=stereo:sample_rate={sr}",
         "-t", f"{max(0.1, duration):.3f}", "-c:a", "aac", "-b:a", "192k", out])
    return out


def concat_audio(paths: list[str], out: str) -> str:
    """Concatenate audio files (re-encoded to a single AAC track)."""
    if not paths:
        raise FFmpegError("concat_audio: no inputs")
    if len(paths) == 1:
        run(["-i", paths[0], "-c:a", "aac", "-b:a", "192k", out])
        return out
    args: list[str] = []
    for p in paths:
        args += ["-i", p]
    filt = "".join(f"[{i}:a]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=0:a=1[a]"
    run([*args, "-filter_complex", filt, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", out])
    return out


def tighten(src: str, out: str, *, tail: float = 0.18, threshold_db: float = -45.0,
            min_silence: float = 0.12) -> str:
    """Trim a narration clip's TRAILING silence and leave a short, uniform tail.

    edge-TTS appends a long end-pause to every utterance; concatenating sections
    then stacks those pauses into the "bigger pause than it should" gaps. Trimming
    the trailing silence (word START times are untouched, so captions stay synced)
    and re-padding a consistent ~0.18s tail makes the delivery feel tight + broadcast."""
    af = (f"areverse,silenceremove=start_periods=1:start_threshold={threshold_db}dB:"
          f"start_silence={min_silence}:detection=peak,areverse,apad=pad_dur={max(0.0, tail):.3f}")
    run(["-i", src, "-af", af, "-c:a", "aac", "-b:a", "192k", out])
    return out


def ken_burns_clip(image: str, out: str, duration: float, *,
                   size: tuple[int, int] = (1920, 1080), fps: int = 30,
                   mode: str = "zoom_in") -> str:
    """Smooth, gentle Ken-Burns motion. The previous version jittered because
    zoompan rounds the crop offset to whole INPUT pixels — on a small (1.6×)
    source that's visible stutter. Fix: super-sample the source ~2.4× (so a 1px
    rounding error is sub-pixel in the output) and use a slow, gentle move."""
    W, H = _even(size[0]), _even(size[1])
    dur = max(0.5, float(duration))
    frames = max(2, round(dur * fps))
    su = 2.2
    sw, sh = _even(W * su), _even(H * su)
    p = f"(on/{frames})"          # normalised progress 0..1
    Z = 0.10                       # gentle total zoom (10%)
    zoom_max = 1.0 + Z
    cx = "iw/2-(iw/zoom/2)"
    cy = "ih/2-(ih/zoom/2)"
    if mode == "zoom_out":
        z = f"max(1.0+{Z}*(1-{p}),1.0)"
        x, y = cx, cy
    elif mode == "pan_right":
        z = f"min(1.0+{Z}*{p},{zoom_max})"
        x = f"(iw-iw/zoom)*(0.18+0.64*{p})"
        y = cy
    elif mode == "pan_left":
        z = f"min(1.0+{Z}*{p},{zoom_max})"
        x = f"(iw-iw/zoom)*(0.82-0.64*{p})"
        y = cy
    else:  # zoom_in
        z = f"min(1.0+{Z}*{p},{zoom_max})"
        x, y = cx, cy
    vf = (f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=lanczos,"
          f"crop={sw}:{sh},"
          f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps},"
          f"format=yuv420p")
    run(["-loop", "1", "-i", image, "-t", f"{dur:.3f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(fps), "-an", out])
    return out


def concat_clips(clips: list[str], out: str) -> str:
    if not clips:
        raise FFmpegError("concat_clips: no clips")
    if len(clips) == 1:
        run(["-i", clips[0], "-c", "copy", out])
        return out
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        for c in clips:
            p = str(Path(c).resolve()).replace("\\", "/")
            f.write(f"file '{p}'\n")
        listfile = f.name
    try:
        run(["-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy", out])
    finally:
        Path(listfile).unlink(missing_ok=True)
    return out


def mix_audio(narration: str, music: str | None, out: str, *,
              music_gain_db: float = -20.0, duck: bool = True) -> str:
    """Mix narration with (looped, ducked) background music; length = narration."""
    if not music or not Path(music).exists():
        run(["-i", narration, "-c:a", "aac", "-b:a", "192k", out])
        return out
    gain = f"volume={music_gain_db}dB"
    if duck:
        filt = (f"[1:a]{gain}[mq];"
                f"[mq][0:a]sidechaincompress=threshold=0.06:ratio=8:attack=5:release=300[md];"
                f"[0:a][md]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        filt = f"[1:a]{gain}[mq];[0:a][mq]amix=inputs=2:duration=first:normalize=0[a]"
    run(["-i", narration, "-stream_loop", "-1", "-i", music,
         "-filter_complex", filt, "-map", "[a]", "-c:a", "aac", "-b:a", "192k", out])
    return out


def burn_ass(video: str, ass_path: str, out: str) -> str:
    """Burn an .ass subtitle file into the video (video re-encoded, audio copied)."""
    # ffmpeg subtitles filter needs an escaped path (esp. the Windows drive colon).
    p = str(Path(ass_path).resolve()).replace("\\", "/").replace(":", "\\:")
    vf = f"subtitles='{p}'"
    run(["-i", video, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy", out])
    return out


def mux(video: str, audio: str, out: str, *, faststart: bool = True) -> str:
    extra = ["-movflags", "+faststart"] if faststart else []
    run(["-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", *extra, out])
    return out


def to_vertical(video: str, out: str, *, size: tuple[int, int] = (1080, 1920)) -> str:
    """Reframe a landscape clip to vertical: blurred fill + centred foreground."""
    W, H = _even(size[0]), _even(size[1])
    filt = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
            f"crop={W}:{H},boxblur=24:4[bg];"
            f"[0:v]scale={W}:-2[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    run(["-i", video, "-filter_complex", filt, "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-c:a", "copy", out])
    return out


def image_to_vertical(src: str, out: str, *, size: tuple[int, int] = (1080, 1920)) -> str:
    """Reframe any image onto a 9:16 canvas: the WHOLE image fit inside (no crop),
    centred over a blurred fill of itself — the clean way to turn landscape news
    visuals into Shorts without cutting content off."""
    W, H = _even(size[0]), _even(size[1])
    filt = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=26:3[bg];"
            f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    run(["-i", src, "-filter_complex", filt, "-map", "[v]", "-frames:v", "1", out])
    return out


def video_clip(src: str, out: str, duration: float, *,
               size: tuple[int, int] = (1920, 1080), fps: int = 30) -> str:
    """Real motion b-roll: scale/crop a source video to the frame, loop+trim to
    EXACTLY `duration`, drop audio, re-encode to match the still clips so it
    concatenates seamlessly with the Ken-Burns clips."""
    W, H = _even(size[0]), _even(size[1])
    dur = max(0.5, float(duration))
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,"
          f"crop={W}:{H},fps={fps},format=yuv420p")
    run(["-stream_loop", "-1", "-i", src, "-t", f"{dur:.3f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(fps), "-an", out])
    return out


def _prep_source(src: str, *, min_side: int = 1320) -> str:
    """Upscale small / low-res source images (lanczos + unsharp) so they stay crisp
    when shown big. Returns the original path if it is already large enough."""
    try:
        from PIL import Image, ImageFilter
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(src).convert("RGB")
        w, h = im.size
        if max(w, h) >= min_side:
            return src
        scale = min(3.0, max(1.6, min_side / max(1, max(w, h))))
        im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=130, threshold=2))
        out = str(Path(src).with_name(Path(src).stem + "_hi.png"))
        im.save(out)
        return out
    except Exception:
        return src


def _fit_canvas(src: str, out_png: str, W: int, H: int, *, margin: int = 6) -> str:
    """Fill the frame with the image as BIG as its aspect allows (no crop) over a
    blurred fill of itself. A tiny margin so the content dominates the screen instead
    of sitting small in the middle."""
    fw, fh = _even(W - 2 * margin), _even(H - 2 * margin)
    filt = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:4[bg];"
            f"[0:v]scale={fw}:{fh}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    run(["-i", src, "-filter_complex", filt, "-map", "[v]", "-frames:v", "1", out_png])
    return out_png


def _fit_still(src: str, out: str, dur: float, *, size: tuple[int, int], fps: int) -> str:
    """Image filled big on the frame and held STILL (no zoom/pan) so fine chart text
    and numbers never shimmer. Motion in authored videos comes from cuts between real
    sources and custom graphic cards, not from shaking the stills."""
    W, H = _even(size[0]), _even(size[1])
    fitted = str(Path(out).with_suffix(".fit.png"))
    _fit_canvas(src, fitted, W, H)
    run(["-loop", "1", "-framerate", str(fps), "-i", fitted, "-t", f"{dur:.3f}",
         "-vf", "format=yuv420p", "-r", str(fps),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-an", out])
    return out


def chart_clip(src: str, out: str, duration: float, *,
               size: tuple[int, int] = (1920, 1080), fps: int = 30) -> str:
    """Show a real image BIG and readable. Low-res sources are upscaled; tall/portrait
    images are SCROLLED (so they fill the full width instead of sitting tiny in the
    middle), wide images are fit-filled with a gentle zoom."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    W, H = _even(size[0]), _even(size[1])
    dur = max(0.6, float(duration))
    src = _prep_source(src)
    try:
        w0, h0 = Image.open(src).size
    except Exception:
        w0, h0 = (W, H)
    if h0 / max(1, w0) >= 1.15:               # tall/portrait → pan it (fills the width)
        return scroll_clip(src, out, dur, size=size, fps=fps, _prepped=True)
    return _fit_still(src, out, dur, size=size, fps=fps)


def scroll_clip(tall_img: str, out: str, duration: float, *,
                size: tuple[int, int] = (1920, 1080), fps: int = 30,
                _prepped: bool = False) -> str:
    """Smooth "scroll down the page": crop a W:H window at the image's NATIVE width and
    pan it top→bottom, then downscale to the frame. The native-res crop + downscale +
    true per-frame rate kill the old ~10-fps judder. Not tall enough → fit instead."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    W, H = _even(size[0]), _even(size[1])
    dur = max(0.8, float(duration))
    if not _prepped:
        tall_img = _prep_source(tall_img, min_side=1600)
    try:
        w0, h0 = Image.open(tall_img).size
    except Exception:
        w0, h0 = (W, H)
    crop_h = _even(round(H * w0 / max(1, W)))   # a W:H window at the image's native width
    if h0 <= crop_h + 16:                        # not tall enough to scroll → fit it
        return _fit_still(tall_img, out, dur, size=size, fps=fps)
    # crop window y travels 0 -> (ih-crop_h); commas inside the expr are escaped (\,)
    # so ffmpeg keeps them as part of crop's arg instead of as filter separators.
    y = f"min(max((ih-{crop_h})*(t/{dur:.3f})\\,0)\\,ih-{crop_h})"
    vf = f"crop={w0}:{crop_h}:0:{y},scale={W}:{H}:flags=lanczos,format=yuv420p"
    run(["-loop", "1", "-framerate", str(fps), "-i", tall_img, "-t", f"{dur:.3f}", "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(fps), "-an", out])
    return out


def color_clip(out: str, duration: float, *, size: tuple[int, int] = (1920, 1080),
               fps: int = 30, color: str = "black") -> str:
    W, H = _even(size[0]), _even(size[1])
    run(["-f", "lavfi", "-i", f"color=c={color}:s={W}x{H}:r={fps}",
         "-t", f"{max(0.3, float(duration)):.3f}", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", out])
    return out


def render_slideshow(images: list[str], durations: list[float], audio: str, out: str, *,
                     size: tuple[int, int] = (1920, 1080), fps: int = 30,
                     ass: str | None = None, music: str | None = None,
                     modes: list[str] | None = None, kinds: list[str] | None = None,
                     workdir: str | None = None) -> str:
    """End-to-end: visuals (Ken-Burns stills and/or real video b-roll) + narration
    (+music) (+captions) -> mp4. `kinds[i]` of 'video' uses images[i] as a video clip."""
    assert len(images) == len(durations) and images, "images/durations mismatch"
    wd = Path(workdir or tempfile.mkdtemp(prefix="render_"))
    wd.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, (img, dur) in enumerate(zip(images, durations)):
        clip = str(wd / f"clip_{i:03d}.mp4")
        kind = kinds[i] if kinds and i < len(kinds) else "image"
        try:
            if kind == "video":
                video_clip(img, clip, dur, size=size, fps=fps)
            else:
                mode = (modes[i] if modes and i < len(modes) else _KB_MODES[i % len(_KB_MODES)])
                ken_burns_clip(img, clip, dur, size=size, fps=fps, mode=mode)
        except Exception:
            color_clip(clip, dur, size=size, fps=fps)
        clips.append(clip)
    silent = str(wd / "silent.mp4")
    concat_clips(clips, silent)

    mixed = str(wd / "audio_mixed.m4a")
    mix_audio(audio, music, mixed)

    video_track = silent
    if ass:
        subbed = str(wd / "subbed.mp4")
        burn_ass(silent, ass, subbed)
        video_track = subbed

    mux(video_track, mixed, out)
    return out
