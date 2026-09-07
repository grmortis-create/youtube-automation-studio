"""Build burned-in caption files (.ass / .srt) from word-level timings.

edge-tts gives us exact word boundaries, so we can render snappy, perfectly
synced phrase captions WITHOUT Whisper. Two presets:
  * "long"  — bottom-centred, comfortable reading lines (16:9)
  * "short" — big centred punchy phrases for vertical Shorts
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass
class _W:
    word: str
    start: float
    end: float


def _coerce(words: Iterable) -> list[_W]:
    out: list[_W] = []
    for w in words:
        if isinstance(w, dict):
            out.append(_W(str(w.get("word", "")).strip(),
                          float(w.get("start", 0.0)), float(w.get("end", 0.0))))
        else:  # WordMark dataclass
            out.append(_W(str(getattr(w, "word", "")).strip(),
                          float(getattr(w, "start", 0.0)), float(getattr(w, "end", 0.0))))
    return [w for w in out if w.word]


def _fmt_ass(t: float) -> str:
    if t < 0:
        t = 0.0
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    cs = int(round((t - int(t)) * 100))
    if cs == 100:
        cs = 0
        s += 1
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _fmt_srt(t: float) -> str:
    if t < 0:
        t = 0.0
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = int(t % 60)
    ms = int(round((t - int(t)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def group_lines(words: list[_W], *, max_chars: int, max_words: int,
                max_dur: float) -> list[tuple[float, float, str]]:
    lines: list[tuple[float, float, str]] = []
    cur: list[_W] = []
    for w in words:
        if cur:
            line_chars = sum(len(x.word) + 1 for x in cur) + len(w.word)
            dur = w.end - cur[0].start
            if line_chars > max_chars or len(cur) >= max_words or dur > max_dur:
                lines.append((cur[0].start, cur[-1].end, " ".join(x.word for x in cur)))
                cur = []
        cur.append(w)
    if cur:
        lines.append((cur[0].start, cur[-1].end, " ".join(x.word for x in cur)))
    # close any gaps so captions don't flicker off briefly
    for i in range(len(lines) - 1):
        s, e, t = lines[i]
        nxt = lines[i + 1][0]
        if nxt - e < 0.25:
            lines[i] = (s, nxt, t)
    return lines


_PRESETS = {
    # font, alignment, marginV, marginL, marginR, max_chars, max_words, max_dur, outline, shadow
    # max_chars stays conservative and WrapStyle=0 (smart wrap, set in the header)
    # makes any long line break onto a 2nd line INSIDE the safe margins instead of
    # running off the left/right edges of the frame (the Shorts clipping bug).
    "long":  dict(font=56, align=2, marginv=80,  marginl=100, marginr=100, max_chars=38, max_words=8, max_dur=3.2, outline=3, shadow=1),
    "short": dict(font=76, align=5, marginv=60,  marginl=90,  marginr=90,  max_chars=15, max_words=3, max_dur=1.5, outline=5, shadow=2),
    # sing-along lyrics for the kids channel: big, bottom-third, well inside frame.
    "kids":  dict(font=72, align=2, marginv=200, marginl=120, marginr=120, max_chars=22, max_words=6, max_dur=2.4, outline=6, shadow=2),
}


def _group_word_lines(words: list[_W], *, max_chars: int, max_words: int,
                      max_dur: float) -> list[list[_W]]:
    """Same grouping as group_lines() but keeps the per-word objects, so the
    karaoke path can time each word's fill."""
    lines: list[list[_W]] = []
    cur: list[_W] = []
    for w in words:
        if cur:
            line_chars = sum(len(x.word) + 1 for x in cur) + len(w.word)
            dur = w.end - cur[0].start
            if line_chars > max_chars or len(cur) >= max_words or dur > max_dur:
                lines.append(cur)
                cur = []
        cur.append(w)
    if cur:
        lines.append(cur)
    return lines


def _karaoke_text(line: list[_W], *, upper: bool = False) -> str:
    """Build an ASS \\kf karaoke line: each word fills with the highlight colour
    over its sung duration (the classic sing-along effect)."""
    parts: list[str] = []
    n = len(line)
    for i, w in enumerate(line):
        nxt = line[i + 1].start if i + 1 < n else w.end
        cs = max(1, int(round((nxt - w.start) * 100)))   # centiseconds until next word
        word = _escape(w.word)
        if upper:
            word = word.upper()
        parts.append(f"{{\\kf{cs}}}{word} ")
    return "".join(parts).rstrip()


def build_ass(words, out_path: str, *, width: int, height: int,
              style: str = "long", font_name: str = "Arial",
              primary: str = "&H00FFFFFF", outline_colour: str = "&H00101010",
              karaoke: bool = False, highlight: str = "&H0000E1FF") -> str:
    cfg = _PRESETS.get(style, _PRESETS["long"])
    ws = _coerce(words)
    # scale font to the actual render height (presets tuned for 1080 / 1920).
    # Only the vertical "short" preset references 1920; long-form & kids ref 1080.
    ref = 1920 if style == "short" else 1080
    fontsize = max(20, int(cfg["font"] * (height / ref)))
    marginl = int(cfg.get("marginl", 80) * (width / (1080 if style == "short" else 1920)))
    marginr = int(cfg.get("marginr", 80) * (width / (1080 if style == "short" else 1920)))
    # Karaoke (sing-along) swaps the colours: words start white (SecondaryColour)
    # and fill to the bright highlight (PrimaryColour) exactly as they're sung.
    primary_colour = highlight if karaoke else primary
    secondary_colour = primary if karaoke else "&H000000FF"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{fontsize},{primary_colour},{secondary_colour},{outline_colour},&H80000000,-1,0,0,0,100,100,0,0,1,{cfg['outline']},{cfg['shadow']},{cfg['align']},{marginl},{marginr},{cfg['marginv']},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    upper = (style == "short")
    rows = []
    if karaoke:
        for line in _group_word_lines(ws, max_chars=cfg["max_chars"], max_words=cfg["max_words"],
                                      max_dur=cfg["max_dur"]):
            if not line:
                continue
            rows.append(f"Dialogue: 0,{_fmt_ass(line[0].start)},{_fmt_ass(line[-1].end)},"
                        f"Default,,0,0,0,,{_karaoke_text(line, upper=upper)}")
    else:
        for s, e, text in group_lines(ws, max_chars=cfg["max_chars"], max_words=cfg["max_words"],
                                      max_dur=cfg["max_dur"]):
            rows.append(f"Dialogue: 0,{_fmt_ass(s)},{_fmt_ass(e)},Default,,0,0,0,,"
                        f"{_escape(text.upper() if upper else text)}")
    from pathlib import Path
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
    return out_path


def build_srt(words, out_path: str, *, max_chars: int = 42, max_words: int = 9,
              max_dur: float = 3.5) -> str:
    ws = _coerce(words)
    lines = group_lines(ws, max_chars=max_chars, max_words=max_words, max_dur=max_dur)
    from pathlib import Path
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out = []
    for i, (s, e, text) in enumerate(lines, 1):
        out.append(f"{i}\n{_fmt_srt(s)} --> {_fmt_srt(e)}\n{text}\n")
    Path(out_path).write_text("\n".join(out), encoding="utf-8")
    return out_path


def _hex(c: str | None) -> str:
    """#RRGGBB (or bare RRGGBB / an existing &H..) → ASS &H00BBGGRR."""
    if not c:
        return "&H00FFFFFF"
    c = str(c).strip()
    if c.lower().startswith("&h"):
        return c
    c = c.lstrip("#")
    if len(c) == 6:
        try:
            int(c, 16)
            return "&H00" + c[4:6] + c[2:4] + c[0:2]
        except ValueError:
            pass
    return "&H00FFFFFF"


# Caption STYLE PRESETS for short-form clips — the "look": font + fill + active-word
# colour + stroke + placement. Colours are #RRGGBB (converted to ASS at build time).
# Placement follows the researched safe-zone (lower-middle, clear of platform UI).
CAPTION_STYLES: dict = {
    "karaoke": {"label": "Karaoke Gold", "font": "Arial", "fill": "FFFFFF", "active": "FFE100",
                "outline": "101010", "outline_w": 5, "shadow": 2, "upper": True, "marginv": 320, "align": 2},
    "hormozi": {"label": "Hormozi", "font": "Arial Black", "fill": "FFFFFF", "active": "FFD93D",
                "outline": "000000", "outline_w": 8, "shadow": 1, "upper": True, "marginv": 600, "align": 2},
    "beast":   {"label": "Beast Green", "font": "Arial Black", "fill": "FFFFFF", "active": "22C55E",
                "outline": "000000", "outline_w": 8, "shadow": 1, "upper": True, "marginv": 600, "align": 2},
    "pop":     {"label": "Pop Cyan", "font": "Arial Black", "fill": "FFFFFF", "active": "18C6FF",
                "outline": "052436", "outline_w": 7, "shadow": 2, "upper": True, "marginv": 560, "align": 2},
    "clean":   {"label": "Clean White", "font": "Arial", "fill": "FFFFFF", "active": "F2F2F2",
                "outline": "101010", "outline_w": 3, "shadow": 1, "upper": False, "marginv": 520, "align": 2},
}


def caption_style_list() -> list[dict]:
    """For the editor's style picker: id, label, default highlight colour, font."""
    return [{"id": k, "label": v["label"], "active": "#" + v["active"], "font": v["font"]}
            for k, v in CAPTION_STYLES.items()]


def build_short_ass(words, heading: str, out_path: str, *, width: int, height: int,
                    total_dur: float, cta: str = "WATCH THE FULL VIDEO",
                    captions: bool = True, style: str = "karaoke", brand: dict | None = None) -> str:
    """Caption/overlay track for a vertical short: a bold HOOK banner up top, big
    word-synced captions in the safe-zone, and a centred CTA card for the last ~2s.

    ``style`` picks a preset from CAPTION_STYLES (Hormozi / Beast / …); ``brand``
    overrides {caption_font, caption_fill, caption_active, uppercase} from a brand kit."""
    preset = CAPTION_STYLES.get(style) or CAPTION_STYLES["karaoke"]
    b = brand or {}
    font = b.get("caption_font") or preset["font"]
    fill = _hex(b.get("caption_fill") or preset["fill"])
    active = _hex(b.get("caption_active") or preset["active"])
    outline_c = _hex(preset["outline"])
    ow, sh = preset["outline_w"], preset["shadow"]
    upper = bool(b["uppercase"]) if "uppercase" in b else preset["upper"]
    marginv = max(40, int(preset["marginv"] * height / 1920))
    align = preset["align"]

    head_fs = max(40, int(58 * height / 1920))
    cap_fs = max(44, int(80 * height / 1920))
    cta_fs = max(52, int(92 * height / 1920))
    cta_start = max(0.5, total_dur - 2.0)
    up = (lambda t: t.upper()) if upper else (lambda t: t)

    # Cap style: karaoke fills SecondaryColour(fill/white) → PrimaryColour(active).
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Top,{font},{head_fs},{fill},&H000000FF,{outline_c},&H8C000000,-1,0,0,0,100,100,0,0,3,6,0,8,90,90,150,1
Style: Cap,{font},{cap_fs},{active},{fill},{outline_c},&H80000000,-1,0,0,0,100,100,0,0,1,{ow},{sh},{align},90,90,{marginv},1
Style: CTA,{font},{cta_fs},{active},&H000000FF,{outline_c},&HA0000000,-1,0,0,0,100,100,0,0,3,7,0,5,90,90,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = []
    if heading:
        rows.append(f"Dialogue: 0,{_fmt_ass(0)},{_fmt_ass(cta_start)},Top,,0,0,0,,{_escape(up(heading))}")
    if captions:
        for line in _group_word_lines(_coerce(words), max_chars=18, max_words=4, max_dur=1.4):
            if line:
                rows.append(f"Dialogue: 0,{_fmt_ass(line[0].start)},"
                            f"{_fmt_ass(min(line[-1].end, cta_start))},Cap,,0,0,0,,"
                            f"{_karaoke_text(line, upper=upper)}")
    if cta:
        rows.append(f"Dialogue: 0,{_fmt_ass(cta_start)},{_fmt_ass(total_dur)},CTA,,0,0,0,,{_escape(up(cta))}")
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
    return out_path
