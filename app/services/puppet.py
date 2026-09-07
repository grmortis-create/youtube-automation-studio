"""2.5D puppet animation — a singing, dancing cartoon character for kids songs.

Tier-1 of the Kids Studio pipeline (free, no external installs): composites a cut-out
character over a scene with beat-synced bounce / squash-stretch / sway and audio-energy
lip-flap, streamed frame-by-frame to ffmpeg (no temp PNGs) and muxed with the song.
The 3D Blender renderer is the upgrade tier (see app/services/blender3d.py).
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


# ── helpers ───────────────────────────────────────────────────────────────
def cutout(src: str, out: str, *, thresh: int = 60) -> str:
    """Background removal by flood-fill from the frame EDGES (connectivity-based), so a
    green character on a green background is preserved — only the background actually
    touching the edges is removed (the character's outline stops the fill)."""
    im = Image.open(src).convert("RGB")
    W, H = im.size
    fill = (255, 0, 255)
    seeds = [(2, 2), (W - 3, 2), (2, H - 3), (W - 3, H - 3),
             (W // 2, 2), (W // 2, H - 3), (2, H // 2), (W - 3, H // 2)]
    for s in seeds:
        try:
            ImageDraw.floodfill(im, s, fill, thresh=thresh)
        except Exception:
            pass
    rgba = im.convert("RGBA")
    try:
        import numpy as np
        a = np.asarray(rgba).copy()
        m = (a[..., 0] == 255) & (a[..., 1] == 0) & (a[..., 2] == 255)
        a[..., 3] = np.where(m, 0, a[..., 3])
        rgba = Image.fromarray(a, "RGBA")
    except Exception:
        px = rgba.load()
        for y in range(H):
            for x in range(W):
                if px[x, y][:3] == fill:
                    px[x, y] = (255, 0, 255, 0)
    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    rgba.save(out)
    return out


def _envelope(audio_path: str, fps: int, dur: float) -> list:
    """Per-frame normalized RMS energy (0..1) for lip-flap."""
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    sr = 8000
    p = subprocess.run([ff, "-v", "quiet", "-i", audio_path, "-ac", "1", "-ar", str(sr),
                        "-f", "s16le", "-"], capture_output=True)
    n = max(1, int(dur * fps))
    try:
        import numpy as np
        s = np.frombuffer(p.stdout, dtype="<i2").astype("float32")
        if s.size == 0:
            return [0.0] * n
        idx = np.linspace(0, s.size, n + 1).astype(int)
        env = np.array([np.sqrt(np.mean(np.square(s[idx[i]:idx[i + 1]] or s[:1]))) if idx[i + 1] > idx[i]
                        else 0.0 for i in range(n)])
        env = env / (env.max() or 1.0)
        return [float(min(1.0, e * 1.35)) for e in env]
    except Exception:
        import array
        s = array.array("h"); s.frombytes(p.stdout)
        if not len(s):
            return [0.0] * n
        spf = max(1, len(s) // n)
        env = []
        for i in range(n):
            ch = s[i * spf:(i + 1) * spf] or s[:1]
            env.append(math.sqrt(sum(x * x for x in ch) / len(ch)) / 32768.0)
        mx = max(env) or 1.0
        return [min(1.0, e / mx * 1.35) for e in env]


# ── main render ───────────────────────────────────────────────────────────
def animate(character_png: str, audio_path: str, out_mp4: str, *, scene_png: str | None = None,
            size=(1920, 1080), fps: int = 24, bpm: float = 110.0,
            mouth_anchor=(0.5, 0.46), char_scale: float = 0.55) -> str:
    """Render the character singing+dancing to `audio_path` → out_mp4 (with audio)."""
    from ..services import ffmpeg as ff
    import imageio_ffmpeg
    FFEXE = imageio_ffmpeg.get_ffmpeg_exe()
    W, H = int(size[0]), int(size[1])
    W -= W % 2; H -= H % 2
    dur = float(ff.media_duration(audio_path) or 30.0)
    n = max(1, int(dur * fps))
    env = _envelope(audio_path, fps, dur)

    char0 = Image.open(character_png).convert("RGBA")
    th = int(H * char_scale)
    char0 = char0.resize((max(1, int(char0.width * th / char0.height)), th), Image.LANCZOS)
    cw, chh = char0.size

    if scene_png and Path(scene_png).exists():
        bg = Image.open(scene_png).convert("RGB").resize((W, H), Image.LANCZOS)
    else:
        bg = Image.new("RGB", (W, H), (150, 210, 240))

    mx0, my0 = int(mouth_anchor[0] * cw), int(mouth_anchor[1] * chh)
    beat_hz = bpm / 60.0
    base_x = (W - cw) // 2
    base_y = int(H * 0.90) - chh           # feet near 90% height

    # ground shadow (squashes as the character hops)
    shadow = Image.new("RGBA", (int(cw * 0.8), int(chh * 0.16)), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse([0, 0, shadow.width - 1, shadow.height - 1], fill=(0, 0, 0, 90))
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))

    cmd = [FFEXE, "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
           "-i", "-", "-i", audio_path, "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out_mp4]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(n):
            t = i / fps
            e = env[i] if i < len(env) else 0.0
            hop = abs(math.sin(math.pi * t * beat_hz)) ** 1.5
            dy = -int(H * 0.06 * hop)
            sx = 1.0 + 0.05 * hop
            sy = 1.0 - 0.06 * hop + 0.03 * e
            rot = 4.0 * math.sin(2 * math.pi * 0.22 * t)

            cf = char0.resize((max(1, int(cw * sx)), max(1, int(chh * sy))), Image.LANCZOS)
            if e > 0.05:                                   # open mouth ∝ energy
                cf = cf.copy()
                d = ImageDraw.Draw(cf)
                ow = int(cw * 0.11); oh = int(chh * 0.02 + chh * 0.07 * min(1.0, e))
                cx, cy = int(mx0 * sx), int(my0 * sy)
                d.ellipse([cx - ow // 2, cy - oh // 2, cx + ow // 2, cy + oh // 2], fill=(110, 40, 55, 255))
            cfr = cf.rotate(rot, expand=True, resample=Image.BICUBIC)

            frame = bg.copy()
            sw = shadow.resize((max(1, int(shadow.width * (1.0 - 0.25 * hop))), shadow.height))
            frame.paste(sw, ((W - sw.width) // 2, base_y + chh - sw.height // 2), sw)
            px = base_x - (cfr.width - cw) // 2
            py = base_y + dy - (cfr.height - chh) // 2
            frame.paste(cfr, (px, py), cfr)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        proc.wait()
    return out_mp4
