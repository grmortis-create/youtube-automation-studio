"""Live clipper — watch a stream, notice the moment, cut it before anyone else.

For every enabled :class:`~app.models.LiveWatch` a watcher thread:

1. **Waits for the stream** (checks every minute while the channel is offline).
2. **Buffers the stream** with its own HLS reader: new segments are fetched as
   the playlist grows and kept on disk for ``live_buffer_minutes``. Owning the
   reader (instead of piping to ffmpeg) is what lets it drop Twitch's stitched
   ad segments and stamp each segment with the wall-clock time it arrived — the
   same clock the chat messages carry.
3. **Reads the chat** — Twitch IRC (anonymous), Kick (the Pusher socket the web
   page uses) or YouTube (yt-dlp's live-chat reader) — and measures, second by
   second, how fast messages come and how many are reactions (KEKW, LMAO, 💀,
   "clip it"…). It also measures the loudness of each segment.
4. **Detects the moment**: the last 5 seconds against the stream's own last
   5 minutes (a z-score), so a small chat and a 50k-viewer chat both work.
5. **Cuts** from ``live_pre_seconds`` before the reaction to
   ``live_post_seconds`` after it, saves it as a Clip (origin ``live``) and, by
   default, renders the vertical short at once.

Chat reacts a few seconds AFTER the event and viewers' players run a few
seconds behind the newest segment, so the cut is anchored at
``spike − reaction_delay`` and starts well before that.
"""
from __future__ import annotations

import json
import logging
import math
import random
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

import httpx

from ..config import LIVE_DIR, settings
from ..db import session_scope
from ..models import Clip, JobType, LiveWatch
from . import ffmpeg

log = logging.getLogger("live")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0 Safari/537.36")

# Words and emotes that mean "something just happened". Lower-case, matched as
# whole tokens; emoji are matched anywhere in the message.
REACTIONS = {
    "kekw", "lul", "lol", "lmao", "lmfao", "omegalul", "icant", "kekl", "pepelaugh", "xd",
    "pog", "pogchamp", "poggers", "pogu", "w", "ww", "www", "l", "ll", "clip", "clipit",
    "omg", "wtf", "what", "whattt", "no", "noway", "holy", "bro", "yo", "sheesh", "insane",
    "monkas", "monkaw", "kappa", "sadge", "aware", "classic", "+2", "-2", "rip", "ratio",
    "goat", "wow", "hahaha", "hahahaha", "😂", "💀", "🤣", "😭", "🔥", "😳", "😱",
}
_EMOJI = ("😂", "💀", "🤣", "😭", "🔥", "😳", "😱")
_TOKEN = re.compile(r"[\w+\-']+", re.UNICODE)

REACTION_DELAY = 6.0      # chat lag + viewer player buffer, seconds


# ══════════════════════════════════════════════════════════════════════════
# channel parsing + stream resolution
# ══════════════════════════════════════════════════════════════════════════
def parse_channel(text: str) -> tuple[str, str, str]:
    """'https://twitch.tv/xqc' | 'kick:adinross' | '@lofigirl' → (platform, channel, url)."""
    t = (text or "").strip()
    m = re.match(r"^(twitch|kick|youtube|yt)\s*[:/]\s*(.+)$", t, re.I)
    if m:
        plat = m.group(1).lower().replace("yt", "youtube")
        return _canon(plat, m.group(2).strip().lstrip("@"))
    low = t.lower()
    if "twitch.tv/" in low:
        name = re.split(r"[/?#]", low.split("twitch.tv/", 1)[1])[0]
        return _canon("twitch", name)
    if "kick.com/" in low:
        name = re.split(r"[/?#]", low.split("kick.com/", 1)[1])[0]
        return _canon("kick", name)
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube", t, t
    if t.startswith("@"):
        return _canon("youtube", t[1:])
    raise ValueError("paste a Twitch / Kick / YouTube channel link (or e.g. 'twitch:name')")


def _canon(platform: str, name: str) -> tuple[str, str, str]:
    name = name.strip().strip("/")
    if platform == "twitch":
        return "twitch", name.lower(), f"https://www.twitch.tv/{name.lower()}"
    if platform == "kick":
        return "kick", name.lower(), f"https://kick.com/{name.lower()}"
    handle = name if name.startswith("@") else "@" + name
    return "youtube", handle, f"https://www.youtube.com/{handle}/live"


class Offline(Exception):
    """The channel is not live right now."""


def _kick_channel(slug: str) -> dict:
    """Kick's channel JSON (chatroom id + playback URL). Cloudflare guards it, so
    go through curl_cffi with a browser fingerprint."""
    from curl_cffi import requests as creq
    r = creq.get(f"https://kick.com/api/v2/channels/{slug}", impersonate="chrome", timeout=15)
    if r.status_code != 200:
        raise RuntimeError(f"kick api {r.status_code}")
    return r.json()


def resolve_stream(platform: str, url: str, channel: str, *, max_height: int = 720) -> dict:
    """{"playlist": media-playlist URL, "title", "chat": {...}} or raise Offline."""
    if platform == "kick":
        try:
            data = _kick_channel(channel)
        except Exception as e:  # noqa: BLE001
            log.debug("kick api failed (%s) — trying yt-dlp", e)
            data = {}
        if data:
            live = data.get("livestream")
            if not live or not live.get("is_live", True):
                raise Offline("offline")
            pb = data.get("playback_url")
            chat = {"chatroom_id": (data.get("chatroom") or {}).get("id")}
            if pb:
                return {"playlist": _pick_variant(pb, max_height), "title": live.get("session_title", ""),
                        "chat": chat}
    import yt_dlp
    from .sources import ydl_opts
    opts = ydl_opts(skip_download=True, format=f"best[height<={max_height}]/best")
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # noqa: BLE001
        msg = str(e).lower()
        if any(k in msg for k in ("not currently live", "offline", "is not live", "will begin",
                                  "premieres in", "does not exist", "no video formats", "has ended")):
            raise Offline(str(e)[:200]) from e
        raise
    if not info or info.get("live_status") not in (None, "is_live"):
        raise Offline("not live")
    if info.get("is_live") is False:
        raise Offline("not live")
    pl = info.get("url") or ""
    if not pl:
        fmts = [f for f in (info.get("formats") or []) if (f.get("protocol") or "").startswith("m3u8")]
        fmts = [f for f in fmts if (f.get("height") or 0) <= max_height] or fmts
        if fmts:
            pl = sorted(fmts, key=lambda f: f.get("height") or 0)[-1]["url"]
    if not pl:
        raise RuntimeError("no HLS playlist for this stream")
    chat = {}
    if platform == "youtube":
        chat = {"video_url": info.get("webpage_url") or url}
    return {"playlist": pl, "title": info.get("title") or "", "chat": chat}


def _pick_variant(master_url: str, max_height: int) -> str:
    """Master playlist → the best variant ≤ max_height (or the URL itself if it is
    already a media playlist)."""
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": UA}, follow_redirects=True) as c:
            text = c.get(master_url).text
    except Exception:  # noqa: BLE001
        return master_url
    if "#EXT-X-STREAM-INF" not in text:
        return master_url
    best, best_h, lines = None, -1, text.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        m = re.search(r"RESOLUTION=\d+x(\d+)", line)
        h = int(m.group(1)) if m else 0
        uri = next((l.strip() for l in lines[i + 1:] if l.strip() and not l.startswith("#")), None)
        if uri and h <= max_height and h > best_h:
            best, best_h = urljoin(master_url, uri), h
    return best or master_url


# ══════════════════════════════════════════════════════════════════════════
# HLS buffer
# ══════════════════════════════════════════════════════════════════════════
class HLSBuffer:
    """Polls a media playlist, downloads new segments, keeps the last N minutes.

    Each kept segment: ``(seq, t_start, dur, path)`` where ``t_start`` is local
    wall-clock time (arrival time minus duration) — directly comparable with the
    chat timestamps.
    """

    def __init__(self, playlist: str, folder: Path, *, keep_seconds: float,
                 on_segment: Callable[[dict], None] | None = None,
                 drop_twitch_ads: bool = False) -> None:
        self.playlist = playlist
        self.folder = folder
        self.keep = keep_seconds
        self.on_segment = on_segment
        self.drop_ads = drop_twitch_ads
        self.segments: deque[dict] = deque()
        self.init_path: Path | None = None
        self.last_seq = -1
        self.errors = 0
        self.ads_skipped = 0
        self.ended = False
        self.last_accept = time.time()
        # segment identity by broadcast timestamp (PROGRAM-DATE-TIME): stable
        # across sessions, so switching to a fresh playlist never duplicates
        self._seen: deque[str] = deque(maxlen=4000)
        self._seen_set: set[str] = set()
        self._lock = threading.Lock()
        folder.mkdir(parents=True, exist_ok=True)

    def snapshot(self) -> list[dict]:
        with self._lock:
            return list(self.segments)

    def switch(self, playlist: str) -> None:
        """Continue the same buffer from a new session's playlist."""
        with self._lock:
            self.playlist = playlist
            self.last_seq = -1
            self.errors = 0

    def _mark(self, key: str) -> bool:
        """True the first time a segment key is seen."""
        if key in self._seen_set:
            return False
        if len(self._seen) == self._seen.maxlen:
            self._seen_set.discard(self._seen[0])
        self._seen.append(key)
        self._seen_set.add(key)
        return True

    def run(self, stop: threading.Event) -> None:
        with httpx.Client(timeout=15, headers={"User-Agent": UA}, follow_redirects=True) as c:
            while not stop.is_set() and not self.ended:
                target = 2.0
                try:
                    r = c.get(self.playlist)
                    if r.status_code in (403, 404, 410):
                        self.ended = True
                        break
                    r.raise_for_status()
                    target = self._ingest(c, r.text)
                    self.errors = 0
                except Exception as e:  # noqa: BLE001
                    self.errors += 1
                    log.debug("hls poll failed (%d): %s", self.errors, e)
                    if self.errors > 15:
                        self.ended = True
                        break
                stop.wait(max(0.8, min(4.0, target / 2)))

    def _ingest(self, c: httpx.Client, text: str) -> float:
        lines = text.splitlines()
        target = 2.0
        seq = 0
        pending_title = ""
        pending_dur = 0.0
        pending_pdt = ""
        ad_window = False
        has_live_titles = any(l.startswith("#EXTINF") and l.rstrip().endswith(",live") for l in lines)
        for line in lines:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#EXT-X-TARGETDURATION:"):
                target = float(line.split(":", 1)[1] or 2)
            elif line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                seq = int(line.split(":", 1)[1] or 0)
            elif line.startswith("#EXT-X-MAP:") and self.init_path is None:
                m = re.search(r'URI="([^"]+)"', line)
                if m:
                    data = c.get(urljoin(self.playlist, m.group(1))).content
                    self.init_path = self.folder / "init.mp4"
                    self.init_path.write_bytes(data)
            elif line.startswith("#EXT-X-DATERANGE") and "stitched-ad" in line.lower():
                ad_window = True
            elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
                pending_pdt = line.split(":", 1)[1].strip()
            elif line.startswith("#EXTINF:"):
                body = line.split(":", 1)[1]
                dur_s, _, title = body.partition(",")
                pending_dur = float(dur_s or 0)
                pending_title = title.strip()
            elif line.startswith("#EXT-X-ENDLIST"):
                self.ended = True
            elif not line.startswith("#"):
                this_seq = seq
                seq += 1
                is_ad = False
                if self.drop_ads:
                    is_ad = ("amazon" in pending_title.lower()) or \
                            (has_live_titles and pending_title != "live") or \
                            (ad_window and pending_title != "live")
                key, pending_pdt = (pending_pdt or f"seq:{this_seq}"), ""
                if not self._mark(key):
                    continue                  # already have it (or skipped it as an ad)
                self.last_seq = max(self.last_seq, this_seq)
                if is_ad:
                    self.ads_skipped += 1
                    continue
                try:
                    data = c.get(urljoin(self.playlist, line)).content
                except Exception as e:  # noqa: BLE001
                    log.debug("segment %s failed: %s", this_seq, e)
                    continue
                now = time.time()
                path = self.folder / f"{int(now * 1000):014d}.ts"
                path.write_bytes(data)
                self.last_accept = now
                seg = {"seq": this_seq, "t_start": now - pending_dur, "dur": pending_dur, "path": str(path)}
                with self._lock:
                    self.segments.append(seg)
                    while self.segments and now - self.segments[0]["t_start"] > self.keep:
                        old = self.segments.popleft()
                        try:
                            Path(old["path"]).unlink()
                        except OSError:
                            pass
                if self.on_segment:
                    try:
                        self.on_segment(seg)
                    except Exception as e:  # noqa: BLE001
                        log.debug("on_segment failed: %s", e)
        return target

    def cut(self, a: float, b: float, out: str) -> str | None:
        """Write wall-clock window [a, b] to ``out`` (re-encoded, frame-accurate)."""
        segs = [s for s in self.snapshot() if s["t_start"] + s["dur"] > a and s["t_start"] < b]
        if not segs:
            return None
        cat = Path(out).with_suffix(".cat.ts")
        with open(cat, "wb") as f:
            if self.init_path and self.init_path.exists():
                f.write(self.init_path.read_bytes())
            for s in segs:
                try:
                    f.write(Path(s["path"]).read_bytes())
                except OSError:
                    pass
        offset = max(0.0, a - segs[0]["t_start"])
        dur = max(1.0, min(b, segs[-1]["t_start"] + segs[-1]["dur"]) - max(a, segs[0]["t_start"]))
        try:
            _encode_cut(str(cat), out, offset, dur)
        finally:
            try:
                cat.unlink()
            except OSError:
                pass
        return out if Path(out).exists() else None


_NVENC_OK: bool | None = None


def _encode_cut(src: str, out: str, offset: float, dur: float) -> None:
    """Frame-accurate cut; NVENC when the card has it (seconds, not tens of seconds)."""
    global _NVENC_OK
    base = ["-ss", f"{offset:.3f}", "-i", src, "-t", f"{dur:.3f}"]
    tail = ["-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", out]
    if _NVENC_OK is not False:
        try:
            ffmpeg.run([*base, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "21", "-pix_fmt", "yuv420p", *tail],
                       timeout=300)
            _NVENC_OK = True
            return
        except ffmpeg.FFmpegError:
            _NVENC_OK = False
    ffmpeg.run([*base, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", *tail],
               timeout=600)


def segment_loudness(path: str) -> float:
    """RMS loudness (dBFS) of one segment's audio; -90 on failure/silence."""
    try:
        proc = subprocess.run([ffmpeg.FFMPEG, "-hide_banner", "-loglevel", "error", "-i", path,
                               "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                              capture_output=True, timeout=30)
        raw = proc.stdout or b""
        if len(raw) < 200:
            return -90.0
        import numpy as np
        a = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
        rms = float(np.sqrt((a * a).mean() + 1e-12))
        return max(-90.0, 20.0 * math.log10(rms + 1e-9))
    except Exception:  # noqa: BLE001
        return -90.0


# ══════════════════════════════════════════════════════════════════════════
# chat readers — each calls on_msg(ts, text) from its own thread
# ══════════════════════════════════════════════════════════════════════════
def twitch_chat(login: str, on_msg: Callable[[float, str], None], stop: threading.Event) -> None:
    """Anonymous Twitch IRC over WebSocket (read-only, no account needed)."""
    from websockets.sync.client import connect
    while not stop.is_set():
        try:
            with connect("wss://irc-ws.chat.twitch.tv:443", open_timeout=15) as ws:
                ws.send("CAP REQ :twitch.tv/tags twitch.tv/commands")
                ws.send("PASS SCHMOOPIIE")
                ws.send(f"NICK justinfan{random.randint(10000, 99999)}")
                ws.send(f"JOIN #{login.lower()}")
                while not stop.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    for line in str(raw).split("\r\n"):
                        if not line:
                            continue
                        if line.startswith("PING"):
                            ws.send("PONG :tmi.twitch.tv")
                        elif " PRIVMSG #" in line:
                            body = line.split(" PRIVMSG #", 1)[1]
                            text = body.split(" :", 1)[1] if " :" in body else ""
                            on_msg(time.time(), text)
        except Exception as e:  # noqa: BLE001
            log.debug("twitch chat reconnect: %s", e)
            stop.wait(5)


def kick_chat(chatroom_id: int, on_msg: Callable[[float, str], None], stop: threading.Event) -> None:
    """Kick chat through the Pusher socket Kick's own web client uses."""
    from websockets.sync.client import connect
    key = settings.get("kick_pusher_key", "32cbd69e4b950bf97679")
    cluster = settings.get("kick_pusher_cluster", "us2")
    url = (f"wss://ws-{cluster}.pusher.com/app/{key}?protocol=7&client=js"
           "&version=8.4.0-rc2&flash=false")
    while not stop.is_set():
        try:
            with connect(url, open_timeout=15) as ws:
                ws.send(json.dumps({"event": "pusher:subscribe",
                                    "data": {"auth": "", "channel": f"chatrooms.{chatroom_id}.v2"}}))
                while not stop.is_set():
                    try:
                        raw = ws.recv(timeout=1.0)
                    except TimeoutError:
                        continue
                    try:
                        ev = json.loads(raw)
                    except ValueError:
                        continue
                    name = ev.get("event", "")
                    if name == "pusher:ping":
                        ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                    elif name.endswith("ChatMessageEvent"):
                        try:
                            data = json.loads(ev.get("data") or "{}")
                        except ValueError:
                            data = {}
                        on_msg(time.time(), str(data.get("content") or ""))
        except Exception as e:  # noqa: BLE001
            log.debug("kick chat reconnect: %s", e)
            stop.wait(5)


def youtube_chat(video_url: str, folder: Path, on_msg: Callable[[float, str], None],
                 stop: threading.Event) -> None:
    """YouTube live chat via yt-dlp's live-chat reader, tailing its JSON lines."""
    import sys
    folder.mkdir(parents=True, exist_ok=True)
    out_tpl = str(folder / "chat.%(ext)s")
    while not stop.is_set():
        for old in folder.glob("chat*.json*"):
            try:
                old.unlink()
            except OSError:
                pass
        proc = subprocess.Popen([sys.executable, "-m", "yt_dlp", "--skip-download", "--write-subs",
                                 "--sub-langs", "live_chat", "--no-progress", "-q",
                                 "--js-runtimes", "node", "-o", out_tpl, video_url],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pos = 0
        try:
            while not stop.is_set() and proc.poll() is None:
                f = next(iter(folder.glob("chat*.live_chat.json*")), None)
                if f and f.exists():
                    with open(f, "r", encoding="utf-8", errors="ignore") as fh:
                        fh.seek(pos)
                        chunk = fh.read()
                        pos = fh.tell()
                    for line in chunk.splitlines():
                        text = _yt_chat_text(line)
                        if text is not None:
                            on_msg(time.time(), text)
                stop.wait(1.0)
        finally:
            if proc.poll() is None:
                proc.terminate()
        stop.wait(10)


def _yt_chat_text(line: str) -> str | None:
    try:
        ev = json.loads(line)
    except ValueError:
        return None
    acts = (ev.get("replayChatItemAction") or {}).get("actions") or [ev]
    for a in acts:
        item = ((a.get("addChatItemAction") or {}).get("item") or {})
        r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
        if r:
            runs = (r.get("message") or {}).get("runs") or []
            return "".join(x.get("text") or (x.get("emoji") or {}).get("shortcuts", [""])[0] for x in runs)
    return None


# ══════════════════════════════════════════════════════════════════════════
# detector
# ══════════════════════════════════════════════════════════════════════════
class MomentDetector:
    """Rolling per-second chat + loudness series → a z-scored moment signal."""

    WINDOW = 5          # seconds in the "now" window
    BASELINE = 300      # seconds of history the window is compared against
    WARMUP = 90         # no verdicts until this much history exists

    def __init__(self, extra_words: list[str] | None = None) -> None:
        self.t0 = time.time()
        self.msgs: dict[int, int] = {}
        self.react: dict[int, int] = {}
        self.words: dict[int, list[str]] = {}
        self.loud: dict[int, float] = {}
        self.extra = {w.lower() for w in (extra_words or []) if w}
        self._lock = threading.Lock()

    def add_message(self, ts: float, text: str) -> None:
        sec = int(ts)
        low = (text or "").lower()
        toks = _TOKEN.findall(low)
        hit = sum(1 for t in toks if t in REACTIONS or t in self.extra)
        hit += sum(low.count(e) for e in _EMOJI)
        with self._lock:
            self.msgs[sec] = self.msgs.get(sec, 0) + 1
            if hit:
                self.react[sec] = self.react.get(sec, 0) + min(hit, 3)
            if toks:
                self.words.setdefault(sec, []).extend(toks[:6])

    def add_loudness(self, t_start: float, dur: float, db: float) -> None:
        with self._lock:
            for s in range(int(t_start), int(t_start + max(1.0, dur))):
                self.loud[s] = db

    def _trim(self, now: int) -> None:
        cutoff = now - self.BASELINE - 60
        for d in (self.msgs, self.react, self.words, self.loud):
            for k in [k for k in d if k < cutoff]:
                del d[k]

    @staticmethod
    def _z(series: list[float], value: float, floor: float) -> float:
        if len(series) < 6:
            return 0.0
        mu = sum(series) / len(series)
        var = sum((x - mu) ** 2 for x in series) / len(series)
        sd = max(math.sqrt(var), floor, math.sqrt(max(mu, 0.0)) * 0.5)
        return (value - mu) / sd

    def evaluate(self, now: float) -> dict:
        n = int(now) - 1                      # last complete second
        with self._lock:
            self._trim(n)
            win = range(n - self.WINDOW + 1, n + 1)
            cur_m = sum(self.msgs.get(s, 0) for s in win)
            cur_r = sum(self.react.get(s, 0) for s in win)
            # history as non-overlapping 5 s buckets, excluding the current window —
            # and never from before the reader started (empty seconds there are
            # "not listening yet", not "quiet chat")
            hist_m, hist_r, hist_l = [], [], []
            start = max(n - self.WINDOW - self.BASELINE, int(self.t0) + 1)
            for b0 in range(start, n - self.WINDOW + 1 - self.WINDOW + 1, self.WINDOW):
                rng = range(b0, b0 + self.WINDOW)
                hist_m.append(sum(self.msgs.get(s, 0) for s in rng))
                hist_r.append(sum(self.react.get(s, 0) for s in rng))
                ls = [self.loud[s] for s in rng if s in self.loud]
                if ls:
                    hist_l.append(sum(ls) / len(ls))
            cur_l_vals = [self.loud[s] for s in win if s in self.loud]
            cur_l = sum(cur_l_vals) / len(cur_l_vals) if cur_l_vals else None
            words: list[str] = []
            for s in win:
                words.extend(self.words.get(s, []))
        z_m = self._z(hist_m, cur_m, 1.0)
        z_r = self._z(hist_r, cur_r, 1.0)
        z_l = self._z(hist_l, cur_l, 2.0) if cur_l is not None else 0.0
        chat_active = sum(hist_m) > 0 or cur_m > 0
        if chat_active:
            score = z_m + 0.6 * max(0.0, z_r) + 0.4 * max(0.0, z_l)
            if cur_m < 4:                     # a single burst of 2 messages is not a moment
                score = min(score, 1.5)
        else:
            score = 1.6 * max(0.0, z_l)       # audio-only mode (no chat reader)
        warming = now - self.t0 < self.WARMUP
        if warming:
            score = 0.0
        top = [w for w, _ in _count(words).most_common(5)]
        rate = (sum(hist_m) / max(1, len(hist_m) * self.WINDOW)) if hist_m else 0.0
        return {"score": round(score, 2), "z_chat": round(z_m, 2), "z_react": round(z_r, 2),
                "z_audio": round(z_l, 2), "msgs": cur_m, "reactions": cur_r,
                "rate": round(rate, 2), "top_words": top, "t": n, "warming_up": warming}


def _count(items):
    from collections import Counter
    return Counter(items)


# ══════════════════════════════════════════════════════════════════════════
# watcher (one per LiveWatch)
# ══════════════════════════════════════════════════════════════════════════
class Watcher:
    def __init__(self, watch_id: int) -> None:
        self.watch_id = watch_id
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._main, name=f"live-{watch_id}", daemon=True)
        self.buffer: HLSBuffer | None = None
        self.detector: MomentDetector | None = None
        self.state: dict[str, Any] = {"status": "starting"}
        self.last_moment = 0.0
        self.moments = 0

    # -- helpers ----------------------------------------------------------
    def _row(self) -> dict | None:
        with session_scope() as s:
            w = s.get(LiveWatch, self.watch_id)
            return w.model_dump() if w else None

    def _set(self, **fields) -> None:
        self.state.update({k: v for k, v in fields.items() if k != "stats"})
        with session_scope() as s:
            w = s.get(LiveWatch, self.watch_id)
            if not w:
                return
            for k, v in fields.items():
                if k == "stats":
                    w.stats = {**(w.stats or {}), **(v or {})}
                elif hasattr(w, k):
                    setattr(w, k, v)
            w.updated_at = datetime.utcnow()
            s.add(w)

    def _cfg(self, row: dict, name: str, default=None):
        val = (row.get("settings") or {}).get(name)
        return val if val not in (None, "") else settings.get(f"live_{name}", default)

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self.thread.start()

    def _main(self) -> None:
        while not self.stop.is_set():
            row = self._row()
            if not row or not row.get("enabled") or not settings.get("live_enabled", True):
                break
            try:
                info = resolve_stream(row["platform"], row["url"], row["channel"],
                                      max_height=int(settings.get("live_max_height", 720)))
            except Offline:
                self._set(status="waiting")
                self.stop.wait(60)
                continue
            except Exception as e:  # noqa: BLE001
                self._set(status="error", stats={"error": str(e)[:300]})
                self.stop.wait(120)
                continue
            self._session(row, info)
        self._set(status="idle")

    def _session(self, row: dict, info: dict) -> None:
        folder = LIVE_DIR / f"watch_{self.watch_id}"
        seg_dir = folder / "buffer"
        shutil.rmtree(seg_dir, ignore_errors=True)
        keep = float(self._cfg(row, "buffer_minutes", 10)) * 60
        self.detector = MomentDetector(extra_words=(row.get("settings") or {}).get("keywords") or [])
        det = self.detector

        def on_segment(seg: dict) -> None:
            det.add_loudness(seg["t_start"], seg["dur"], segment_loudness(seg["path"]))

        self.buffer = HLSBuffer(info["playlist"], seg_dir, keep_seconds=keep, on_segment=on_segment,
                                drop_twitch_ads=row["platform"] == "twitch")
        session_stop = threading.Event()
        threads = [threading.Thread(target=self.buffer.run, args=(session_stop,), daemon=True)]
        chat = info.get("chat") or {}
        if row["platform"] == "twitch":
            threads.append(threading.Thread(target=twitch_chat, args=(row["channel"], det.add_message, session_stop),
                                            daemon=True))
        elif row["platform"] == "kick" and chat.get("chatroom_id"):
            threads.append(threading.Thread(target=kick_chat, args=(int(chat["chatroom_id"]), det.add_message,
                                                                    session_stop), daemon=True))
        elif row["platform"] == "youtube" and chat.get("video_url"):
            threads.append(threading.Thread(target=youtube_chat, args=(chat["video_url"], folder / "chat",
                                                                       det.add_message, session_stop), daemon=True))
        for t in threads:
            t.start()
        self.state["title"] = info.get("title", "")
        self._set(status="live", last_live_at=datetime.utcnow(),
                  stats={"title": info.get("title", ""), "error": "", "session_started": time.time()})
        log.info("live: watching %s/%s", row["platform"], row["channel"])
        last_switch = time.time()
        try:
            while not self.stop.is_set() and not self.buffer.ended:
                self.stop.wait(1.0)
                row = self._row() or row
                if not row.get("enabled") or not settings.get("live_enabled", True):
                    break
                # A session stuck in ads (Twitch can hold an anonymous session in
                # an ad pod for minutes) gets a fresh playlist; the buffer and its
                # timestamps carry on, so nothing is lost or duplicated.
                now = time.time()
                if (self.buffer.drop_ads and now - self.buffer.last_accept > 90
                        and now - last_switch > 240 and self.buffer.ads_skipped):
                    last_switch = now
                    try:
                        fresh = resolve_stream(row["platform"], row["url"], row["channel"],
                                               max_height=int(settings.get("live_max_height", 720)))
                        self.buffer.switch(fresh["playlist"])
                        log.info("live: %s stuck in ads — switched to a fresh playlist", row["channel"])
                    except Offline:
                        break
                    except Exception as e:  # noqa: BLE001
                        log.debug("live: playlist refresh failed: %s", e)
                sig = det.evaluate(time.time())
                self.state["signal"] = sig
                thr = float(self._cfg(row, "threshold", 3.0))
                cool = float(self._cfg(row, "cooldown_seconds", 90))
                if sig["score"] >= thr and time.time() - self.last_moment > cool:
                    self.last_moment = time.time()
                    peak = sig["t"] - MomentDetector.WINDOW + 1
                    threading.Thread(target=self._cut_moment, args=(row, peak, sig), daemon=True).start()
                if int(time.time()) % 15 == 0:
                    self._set(stats={"signal": sig, "ads_skipped": self.buffer.ads_skipped,
                                     "buffered_seconds": round(sum(s["dur"] for s in self.buffer.snapshot()))})
        finally:
            session_stop.set()
            for t in threads:
                t.join(timeout=5)
            self._set(status="waiting" if not self.stop.is_set() else "idle")

    # -- moments ----------------------------------------------------------
    def clip_now(self, seconds: float = 45.0) -> dict | None:
        """Manual 'clip that!' — cut the last ``seconds`` right now."""
        row = self._row()
        if not row or not self.buffer:
            return None
        now = time.time()
        sig = (self.detector.evaluate(now) if self.detector else {}) | {"manual": True}
        return self._cut_window(row, now - seconds, now, sig, reason="manual")

    def _cut_moment(self, row: dict, spike_t: float, sig: dict) -> None:
        pre = float(self._cfg(row, "pre_seconds", 32))
        post = float(self._cfg(row, "post_seconds", 12))
        event = spike_t - REACTION_DELAY
        a, b = event - pre, event + post
        # wait until the post-roll has actually arrived in the buffer
        deadline = time.time() + post + 25
        while time.time() < deadline and not self.stop.is_set():
            segs = self.buffer.snapshot() if self.buffer else []
            if segs and segs[-1]["t_start"] + segs[-1]["dur"] >= b:
                break
            time.sleep(1.0)
        try:
            self._cut_window(row, a, b, sig, reason="auto")
        except Exception as e:  # noqa: BLE001
            log.warning("live cut failed: %s", e)

    def _cut_window(self, row: dict, a: float, b: float, sig: dict, *, reason: str) -> dict | None:
        if not self.buffer:
            return None
        out_dir = LIVE_DIR / f"watch_{self.watch_id}" / "moments"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(a))
        out = str(out_dir / f"{row['platform']}_{row['channel'].lstrip('@')}_{stamp}.mp4")
        path = self.buffer.cut(a, b, out)
        if not path:
            return None
        dur = round(ffmpeg.media_duration(path), 2)
        words = []
        try:
            from . import transcribe
            words = transcribe.transcribe(path).get("words", [])   # cached → the render reuses it
        except Exception as e:  # noqa: BLE001
            log.debug("moment transcript failed: %s", e)
        title = _moment_title(row, words, sig)
        info = {"title": (self.state.get("title") or ""), "creator": row["channel"].lstrip("@"),
                "platform": row["platform"], "webpage_url": row["url"]}
        Path(path + ".info.json").write_text(json.dumps(info), "utf-8")
        with session_scope() as s:
            c = Clip(source_path=path, origin="live", title=title, caption=title,
                     start_sec=0.0, end_sec=dur, aspect="9:16", status="draft",
                     score=min(100.0, round(20 * max(0.0, sig.get("score", 0)), 1)), auto=reason == "auto",
                     words=[{"word": w["word"], "start": w["start"], "end": w["end"]} for w in words],
                     options={"captions": True},
                     meta={"live": {"watch_id": self.watch_id, "platform": row["platform"],
                                    "channel": row["channel"], "reason": reason, "signal": sig,
                                    "wall_start": a, "wall_end": b},
                           "source": info})
            s.add(c)
            s.flush()
            s.refresh(c)
            clip_id = c.id
        self.moments += 1
        self._set(last_moment_at=datetime.utcnow(), stats={"moments": self.moments})
        try:
            from ..events import bus
            bus.entity_update("clip", {"id": clip_id, "origin": "live", "watch_id": self.watch_id,
                                       "title": title})
        except Exception:  # noqa: BLE001
            pass
        try:
            from .notify import notify
            notify("ready", f"🔴 Live moment: {row['channel']}", title)
        except Exception:  # noqa: BLE001
            pass
        if bool(self._cfg(row, "auto_render", True)):
            from ..jobs import manager
            try:
                manager.submit(JobType.CLIP, title=f"Live moment: {row['channel']}",
                               params={"action": "render", "clip_id": clip_id})
            except Exception as e:  # noqa: BLE001
                log.warning("live render submit failed: %s", e)
        log.info("live moment %s → clip %s (%s)", row["channel"], clip_id, title)
        return {"clip_id": clip_id, "path": path, "seconds": dur, "title": title}


def _moment_title(row: dict, words: list[dict], sig: dict) -> str:
    """A first title from what was said at the peak; the AI title writer can
    improve it later from the Clip editor."""
    said = " ".join(w["word"] for w in words[-40:]).strip()
    if said:
        try:
            from ..providers import llm
            raw = llm.complete(
                "You name livestream clips. Answer with the title only, no quotes.",
                f"Streamer: {row['channel']} ({row['platform']}). Chat was spamming: "
                f"{', '.join(sig.get('top_words', [])[:5])}. What was said: {said[:700]}\n"
                "Write one punchy clip title, max 70 characters, that says what happened.",
                max_tokens=40, temperature=0.6)
            t = raw.strip().strip('"').splitlines()[0][:80]
            if t:
                return t
        except Exception:  # noqa: BLE001
            pass
    top = ", ".join(sig.get("top_words", [])[:3])
    return f"{row['channel']} live moment" + (f" ({top})" if top else "")


# ══════════════════════════════════════════════════════════════════════════
# manager
# ══════════════════════════════════════════════════════════════════════════
class LiveManager:
    def __init__(self) -> None:
        self.watchers: dict[int, Watcher] = {}
        self._lock = threading.Lock()

    def start_all(self) -> None:
        if not settings.get("live_enabled", True):
            return                      # the feature switch is off
        from sqlmodel import select
        with session_scope() as s:
            ids = [w.id for w in s.exec(select(LiveWatch).where(LiveWatch.enabled == True)).all()]  # noqa: E712
        for wid in ids:
            self.ensure(wid)

    def apply(self) -> None:
        """Follow the live_enabled feature switch without a restart."""
        settings.reload()
        if settings.get("live_enabled", True):
            self.start_all()
        else:
            self.stop_all()

    def ensure(self, watch_id: int) -> None:
        if not settings.get("live_enabled", True):
            return
        with self._lock:
            w = self.watchers.get(watch_id)
            if w and w.thread.is_alive():
                return
            w = Watcher(watch_id)
            self.watchers[watch_id] = w
            w.start()

    def stop(self, watch_id: int) -> None:
        with self._lock:
            w = self.watchers.pop(watch_id, None)
        if w:
            w.stop.set()

    def stop_all(self) -> None:
        for wid in list(self.watchers):
            self.stop(wid)

    def runtime(self, watch_id: int) -> dict:
        w = self.watchers.get(watch_id)
        if not w:
            return {"running": False}
        segs = w.buffer.snapshot() if w.buffer else []
        return {"running": w.thread.is_alive(), "signal": w.state.get("signal"),
                "buffered_seconds": round(sum(s["dur"] for s in segs)), "moments": w.moments,
                "ads_skipped": w.buffer.ads_skipped if w.buffer else 0}

    def clip_now(self, watch_id: int, seconds: float = 45.0) -> dict | None:
        w = self.watchers.get(watch_id)
        if not w:
            raise ValueError("this channel is not being watched right now")
        return w.clip_now(seconds)


manager = LiveManager()
