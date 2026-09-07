"""Functional checks on delivered agent slices (no full pipeline needed)."""
import sys as _sys  # UTF-8 stdout: a Windows cp1252 console turns one emoji
for _s in (_sys.stdout, _sys.stderr):  # into a UnicodeEncodeError at the last line
    try: _s.reconfigure(encoding='utf-8', errors='replace')
    except Exception: pass

import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sqlmodel import select  # noqa
from app.db import init_db, session_scope  # noqa
from app.models import Channel, ResearchTopic, Insight  # noqa
from app.providers.base import ensure_loaded  # noqa


def emit(*, level="info", stage="", message="", data=None, progress=None):
    print(f"    · {level:6s} {stage:9s} {message}")


def main():
    init_db(); ensure_loaded()
    with session_scope() as s:
        ch = s.exec(select(Channel)).first()
        cid = ch.id
        print("channel:", cid, ch.niche)

    print("\n[1] research.generate_topics(n=3)")
    from app.pipeline import research
    ids = research.generate_topics(cid, n=3, emit=emit)
    with session_scope() as s:
        ts = [s.get(ResearchTopic, i) for i in ids]
        for t in ts:
            print(f"    - ({t.opportunity:.0f}) {t.title}")

    print("\n[2] tts.synthesize (edge-tts -> audio + word timings)")
    from app.providers import tts
    out = str(ROOT / "data" / "voices" / "_verify.mp3")
    try:
        r = tts.synthesize("What if the internet vanished for a single year?", out)
        print(f"    provider={r.provider} dur={r.duration:.2f}s words={len(r.words)} file_exists={Path(out).exists()}")
        if r.words[:3]:
            print("    first words:", [(w.word, round(w.start,2), round(w.end,2)) for w in r.words[:3]])
    except Exception as e:
        print("    TTS ERROR:", e)

    print("\n[3] learn.run_learn (seeds playbook insights when no analytics yet)")
    from app.pipeline import learn
    res = learn.run_learn(0, {"channel_id": cid}, emit, lambda: False)
    print("    ->", res)
    with session_scope() as s:
        ins = s.exec(select(Insight).where(Insight.channel_id == cid)).all()
        for i in ins[:5]:
            print(f"    [{i.category}] {i.statement[:80]}")

    print("\n[4] portfolio.review_portfolio")
    from app.services import portfolio
    res = portfolio.review_portfolio(0, {}, emit, lambda: False)
    print("    ->", res)
    print("\nVERIFY PIECES DONE ✅")


if __name__ == "__main__":
    main()
