"""Offline checks for the clip pipeline: hunter ranking + parsing, the safety
filter, the publishing package, the live moment detector, schedules and the
engine adapter. No network, no GPU, no LLM.

Run:  python tests/test_clipflow.py
"""
import sys as _sys
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        try:
            fn()
            RESULTS.append((name, True, ""))
        except Exception as e:  # noqa: BLE001
            RESULTS.append((name, False, f"{e}\n{traceback.format_exc(limit=3)}"))
        return fn
    return deco


# ── hunter: YouTube filter codes ───────────────────────────────────────────
@check("youtube filter: today + Shorts, relevance order")
def _():
    from app.services.hunter import _yt_sp
    assert _yt_sp("today") == "EgQIAhAJ", _yt_sp("today")          # 12 04 08 02 10 09
    assert _yt_sp("week") == "EgQIAxAJ", _yt_sp("week")
    cc = _yt_sp("week", cc=True)                                      # date + <4 min + CC, no Shorts type
    import base64
    raw = base64.b64decode(cc)
    assert raw[0] == 0x12 and b"\x30\x01" in raw and b"\x10\x09" not in raw


@check("view / clock / age parsing")
def _():
    from app.services.hunter import _ago, _clock, _views
    assert _views("1.2M views") == 1_200_000
    assert _views("843K") == 843_000
    assert _views("12,345 views") == 12_345
    assert _views("") == 0
    assert _clock("1:05") == 65 and _clock("1:02:03") == 3723
    age = datetime.now(timezone.utc) - _ago("3 hours ago")
    assert timedelta(hours=2.9) < age < timedelta(hours=3.1)
    assert _ago("no date") is None


@check("ranking: velocity, global reach and junk penalties")
def _():
    from app.services.hunter import _cand, rank
    now = datetime.now(timezone.utc)
    cands = [
        _cand(platform="youtube", url="u1", external_id="1", title="Kai Cenat reacts to the crowd",
              views=400_000, duration=30, published_at=now - timedelta(hours=6)),
        _cand(platform="youtube", url="u2", external_id="2", title="Old clip",
              views=500_000, duration=30, published_at=now - timedelta(hours=200)),
        _cand(platform="twitch", url="t1", external_id="3", title="LMAO", views=400, duration=30,
              published_at=now - timedelta(hours=6)),
        _cand(platform="kick", url="k1", external_id="4", title="904385", views=900, duration=30,
              published_at=now - timedelta(hours=6)),
        _cand(platform="youtube", url="u3", external_id="5", title="Best moments compilation",
              views=450_000, duration=30, published_at=now - timedelta(hours=6)),
    ]
    r = rank(cands, max_age_hours=72)
    order = [c["url"] for c in r]
    assert order[0] == "u1", order                       # fresh + big + clean title
    assert order.index("u2") > order.index("u1")          # too old → penalty
    assert order.index("u3") > order.index("u1")          # "compilation" penalty
    score = {c["url"]: c["score"] for c in r}
    assert score["k1"] < score["u1"]                       # numeric-only title penalty


@check("dedupe: same id, known urls and near-identical titles")
def _():
    from app.services.hunter import _cand, dedupe
    a = _cand(platform="twitch", url="t1", external_id="1", title="Kai Cenat falls off the stage in Tokyo")
    b = _cand(platform="youtube", url="y1", external_id="2", title="Kai Cenat falls off the stage in Tokyo!!")
    c = _cand(platform="youtube", url="y2", external_id="3", title="Totally different moment here")
    d = _cand(platform="youtube", url="known", external_id="4", title="Already in the library")
    for x, s in zip((a, b, c, d), (50, 60, 40, 90)):
        x["score"] = s
    out = dedupe([a, b, c, d], {"known"})
    urls = [x["url"] for x in out]
    assert "known" not in urls
    assert ("t1" in urls) != ("y1" in urls)               # one of the two duplicates
    assert "t1" in urls                                     # the Twitch original wins
    assert next(x for x in out if x["url"] == "t1").get("also_seen") == ["y1"]


@check("safety: tragedies blocked, game slang allowed in clip titles")
def _():
    from app.services.hunter import unsafe
    assert unsafe("Streamer dies after setting himself on fire during livestream")
    assert unsafe("Iidasofya suicide attempt livestream")
    assert unsafe("Rapper gets jail time in puppy abuse case")
    assert not unsafe("Kai Cenat reacts to Japan's final boss")
    assert not unsafe("insane 1v5 kill", strict=False)
    assert not unsafe("RIP my run lmao", strict=False)
    assert unsafe("he overdosed on stream", strict=False)


@check("theme parsing: phrases vs accounts")
def _():
    from app.services.hunter import _split_keywords
    phrases, acc = _split_keywords(["kai cenat", "twitch:KaiCenat", "tiktok:@houseofhighlights",
                                    "kick:adinross", "yt:@mrbeast"])
    assert phrases == ["kai cenat"]
    assert acc["twitch"] == ["KaiCenat"] and acc["tiktok"] == ["houseofhighlights"]
    assert acc["kick"] == ["adinross"] and acc["youtube"] == ["mrbeast"]


# ── metadata package ───────────────────────────────────────────────────────
@check("package: hashtags out of captions, junk tags dropped, credit kept")
def _():
    from app.services.metadata import _normalise, post_fields
    data = {"hook": "Mario Kart crash in Japan",
            "youtube": {"title": "Kai Cenat crashes a real Mario Kart #shorts",
                        "description": "Wild ride in Tokyo #shorts #viral",
                        "tags": ["kai cenat", "viral", "Shorts", "mario kart japan"],
                        "hashtags": ["#KaiCenat", "#fyp", "#mariokart"]},
            "tiktok": {"caption": "Kai Cenat in Tokyo\n#kaicenat #fyp", "hashtags": ["#KaiCenat", "#Japan"]}}
    out = _normalise(data, platforms=["youtube", "tiktok"], subject="kai cenat", research={}, source={},
                     transcript="", credit="Credit: @kaicenat on Twitch", long_form=False)
    yt = out["youtube"]
    assert "#" not in yt["title"] and "#" not in yt["description"].split("Credit")[0]
    assert yt["hashtags"][0] == "#shorts" and "#fyp" not in yt["hashtags"]
    assert all(h == h.lower() for h in yt["hashtags"])
    assert "viral" not in yt["tags"] and "shorts" not in yt["tags"] and "kai cenat" in yt["tags"]
    assert "Credit: @kaicenat on Twitch" in yt["description"]
    assert "#" not in out["tiktok"]["caption"].replace("Credit", "")
    assert "Credit: @kaicenat on Twitch" in out["tiktok"]["caption"]
    f = post_fields(out, "youtube")
    assert f["tags"] and f["hashtags"] and f["title"]


# ── live ───────────────────────────────────────────────────────────────────
@check("live: channel parsing")
def _():
    from app.services.live import parse_channel
    assert parse_channel("https://www.twitch.tv/Jynxzi") == ("twitch", "jynxzi", "https://www.twitch.tv/jynxzi")
    assert parse_channel("kick:adinross")[0:2] == ("kick", "adinross")
    assert parse_channel("@lofigirl")[0] == "youtube"
    try:
        parse_channel("not a channel")
        raise AssertionError("should have refused")
    except ValueError:
        pass


@check("live: detector stays quiet while warming up, fires on a real spike")
def _():
    from app.services.live import MomentDetector
    det = MomentDetector()
    t0 = time.time() - 400
    det.t0 = t0
    # 6 minutes of normal chat: ~2 messages/second, a few reactions
    for s in range(360):
        for k in range(2):
            det.add_message(t0 + s + k * 0.3, "hello chat" if (s + k) % 7 else "lol")
        det.add_loudness(t0 + s, 1.0, -30.0)
    calm = det.evaluate(t0 + 300)
    assert not calm["warming_up"] and calm["score"] < 3.0, calm
    # 5-second explosion: 25 messages/second, mostly reactions, louder audio
    for s in range(360, 366):
        for k in range(25):
            det.add_message(t0 + s + k * 0.03, "KEKW KEKW" if k % 2 else "OMEGALUL 😂")
        det.add_loudness(t0 + s, 1.0, -14.0)
    hot = det.evaluate(t0 + 366)
    assert hot["score"] >= 3.0, hot
    assert "kekw" in hot["top_words"] or "omegalul" in hot["top_words"]
    fresh = MomentDetector()
    for k in range(60):
        fresh.add_message(time.time() - 1, "KEKW")
    assert fresh.evaluate(time.time())["score"] == 0.0     # warming up: no verdict


@check("live: HLS reader drops Twitch ads and never duplicates across a playlist switch")
def _():
    import tempfile
    from app.services.live import HLSBuffer

    class _Resp:
        content = b"\x47" * 188

    class _Client:
        def __init__(self):
            self.fetched = []

        def get(self, url):
            self.fetched.append(url)
            return _Resp()

    def playlist(seq, segs, ad=False):
        out = ["#EXTM3U", "#EXT-X-TARGETDURATION:2", f"#EXT-X-MEDIA-SEQUENCE:{seq}"]
        if ad:
            out.append('#EXT-X-DATERANGE:ID="stitched-ad-1",CLASS="twitch-stitched-ad",START-DATE="x"')
        for pdt, title, uri in segs:
            out += [f"#EXT-X-PROGRAM-DATE-TIME:{pdt}", f"#EXTINF:2.000,{title}", uri]
        return "\n".join(out)

    with tempfile.TemporaryDirectory() as td:
        buf = HLSBuffer("https://x/pl.m3u8", Path(td), keep_seconds=600, drop_twitch_ads=True)
        c = _Client()
        buf._ingest(c, playlist(10, [("T1", "live", "a.ts"), ("T2", "live", "b.ts")]))
        buf._ingest(c, playlist(11, [("T2", "live", "b.ts"), ("T3", "Amazon|123", "ad.ts"),
                                     ("T4", "live", "c.ts")], ad=True))
        assert len(buf.snapshot()) == 3 and buf.ads_skipped == 1
        assert not any(u.endswith("ad.ts") for u in c.fetched)
        buf.switch("https://x/fresh.m3u8")                   # new session, new numbering
        buf._ingest(c, playlist(500, [("T2", "live", "b2.ts"), ("T4", "live", "c2.ts"),
                                      ("T5", "live", "d2.ts")]))
        assert len(buf.snapshot()) == 4, len(buf.snapshot())  # only T5 is new
        assert c.fetched[-1].endswith("d2.ts")


# ── schedules ──────────────────────────────────────────────────────────────
@check("hunt schedule: times parsing")
def _():
    from app.services.scheduler import hunt_times
    assert hunt_times({"times": ["09:00", "18:30", "7"]}) == [(7, 0), (9, 0), (18, 30)]
    assert hunt_times({"hour": 9, "minute": 15}) == [(9, 15)]
    assert hunt_times({"times": ["25:00", "x"]}) == []


# ── words ──────────────────────────────────────────────────────────────────
@check("words: window re-basing and voice-over merge")
def _():
    from app.services.remix import _merge_words
    from app.services.transcribe import words_in
    words = [{"word": "a", "start": 1.0, "end": 1.2}, {"word": "b", "start": 5.0, "end": 5.3},
             {"word": "c", "start": 9.0, "end": 9.2}]
    assert words_in(words, 4.0, 10.0) == [{"word": "b", "start": 1.0, "end": 1.3},
                                         {"word": "c", "start": 5.0, "end": 5.2}]
    voice = [{"word": "Hook", "start": 0.9, "end": 1.4}, {"word": "line", "start": 1.4, "end": 1.8}]
    merged = _merge_words(words, voice)
    assert [w["word"] for w in merged] == ["Hook", "line", "b", "c"]   # source "a" hidden under the voice


@check("engine adapter: studio words → engine segments")
def _():
    from app.services.engine_worker import VENDOR, words_to_result
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))
    import os
    os.environ.setdefault("BRIDGECLIP_WORK_ROOT", str(ROOT / "data" / "engine" / "work"))
    from clip_engine.services.transcription_service import TranscriptionResult, TranscriptionService
    res = {"duration": 10.0, "language": "en", "words": [
        {"word": "Hello", "start": 0.5, "end": 0.9}, {"word": "there.", "start": 0.9, "end": 1.3},
        {"word": "Second", "start": 4.0, "end": 4.4}, {"word": "sentence!", "start": 4.4, "end": 9.95}]}
    r = words_to_result(TranscriptionService(), res, None, None, TranscriptionResult)
    assert len(r.segments) == 2, r.segments
    assert r.segments[0].text == "Hello there." and r.segments[1].start_time_ms == 4000
    empty = words_to_result(TranscriptionService(), {"duration": 5, "words": []}, None, None, TranscriptionResult)
    assert empty.segments == []


def main() -> int:
    width = max(len(n) for n, _, _ in RESULTS)
    failed = 0
    for name, ok, err in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}")
        if not ok:
            failed += 1
            print("      " + err.replace("\n", "\n      "))
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
