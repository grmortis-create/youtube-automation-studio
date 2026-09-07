"""Lumi's FLAGSHIP viral song — engineered (not just written) the way 'Baby Shark'
was: a dead-simple chantable hook, the character's NAME inside the hook, an
accumulation structure (a new body-part each verse), call-and-response, a built-in
twinkle dance, counting cues, and 'cognitive-itch' incongruities (Lu-Lu-Lumi
stutter, a FREEZE, a WOO). Suno turns this structure into the actual earworm melody.

  python scripts/seed_lumi_flagship.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, Video, VideoStatus  # noqa: E402
from sqlmodel import select  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

LUMI = ("Lumi the little golden star (plump rounded five-point star, glowing golden-yellow body, "
        "huge sparkly eyes, rosy cheeks, tiny happy smile, small stubby arms and legs)")

LYRICS = (
    "[Intro]\n"
    "Hello, hello, it's Lumi time!\n"
    "Reach up high and start to shine!\n\n"
    "[Pre-Chorus]\n"
    "Hands go up and hands go low,\n"
    "Twinkle, twinkle, here we go!\n\n"
    "[Chorus]\n"
    "Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!\n"
    "Twinkle-doo, twinkle-doo, shine with me!\n"
    "Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!\n"
    "Shine! (shine!) Shine! (shine!) One, two, three!\n\n"
    "[Verse 1]\n"
    "Twinkle with your fingers - wiggle, wiggle, wee!\n"
    "Twinkle with your fingers - can you twinkle with me?\n"
    "(Twinkle, twinkle!) (Twinkle, twinkle!)\n"
    "Twinkle with your fingers, one, two, three!\n\n"
    "[Chorus]\n"
    "Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!\n"
    "Twinkle-doo, twinkle-doo, shine with me!\n"
    "Shine! (shine!) Shine! (shine!) One, two, three!\n\n"
    "[Verse 2]\n"
    "Twinkle with your hands - clap, clap, clap!\n"
    "Twinkle with your hands - give a little tap!\n"
    "(Twinkle, twinkle!) (Twinkle, twinkle!)\n"
    "Twinkle with your hands, one, two, three!\n\n"
    "[Verse 3]\n"
    "Twinkle with your arms - reach up to the sky!\n"
    "Twinkle with your arms - way up high!\n"
    "(Twinkle, twinkle!) (Twinkle, twinkle!)\n"
    "Twinkle with your arms, one, two, three!\n\n"
    "[Bridge - Call & Response]\n"
    "Can you twinkle? (Twinkle, twinkle!)\n"
    "Can you shine? (Shine, shine, shine!)\n"
    "Can you twinkle? (Twinkle, twinkle!)\n"
    "Lumi says you're doing fine!\n\n"
    "[Verse 4 - Big Finale]\n"
    "Twinkle with your WHOLE body - shake, shake, shake!\n"
    "Twinkle everybody - biggest shine you can make!\n"
    "Ready? Freeze... and... SHINE!\n\n"
    "[Final Chorus]\n"
    "Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!\n"
    "Twinkle-doo, twinkle-doo, shine with me!\n"
    "Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!\n"
    "Shine! (shine!) Shine! (shine!) WOO!\n\n"
    "[Outro]\n"
    "You're a little star, it's true -\n"
    "Twinkle, twinkle, I love you!\n"
    "Shine bright!"
)


def scene(line, action, kw):
    return {"line": line, "visual": f"{LUMI} {action}", "keywords": kw}


SONG_PLAN = {
    "title": "Twinkle With Lumi!",
    "style": ("high-energy children's dance-pop, ~120 bpm, four-on-the-floor beat, big hand claps, "
              "bright marimba and glockenspiel sparkles, bouncy synth bass, huge call-and-response kids "
              "choir, ultra-catchy repeated hook, major key, joyful, danceable, wholesome, clear vocals"),
    "theme": "Lumi's signature twinkle dance song - reach up, wiggle and shine along!",
    "lyrics": LYRICS,
    "scenes": [
        scene("Hello, hello, it's Lumi time!",
              "popping up and reaching both arms high with a big sparkle burst, sunny meadow at dusk with the first stars",
              ["hello", "sparkle"]),
        scene("Twinkle-doo, twinkle-doo, Lu-Lu-Lumi!",
              "doing the twinkle star-hands dance, opening and closing its hands, sparkles flying, huge joyful grin",
              ["twinkle", "dance"]),
        scene("Twinkle with your fingers, wiggle wiggle wee!",
              "close up wiggling its little fingers while tiny star friends copy the move",
              ["fingers", "friends"]),
        scene("Twinkle with your hands, clap clap clap!",
              "clapping happily as more star friends join in with claps and sparkles",
              ["hands", "clap"]),
        scene("Twinkle with your arms, reach up to the sky!",
              "reaching both arms way up to the sky as glowing stars swirl all around",
              ["arms", "sky"]),
        scene("Twinkle with your whole body, shake shake shake!",
              "wiggling its whole body then striking a frozen star pose with a giant grin",
              ["shake", "freeze"]),
        scene("Can you twinkle? Twinkle twinkle!",
              "pointing out to the viewer as little friends twinkle back, everyone glowing brighter",
              ["twinkle", "glow"]),
        scene("Twinkle, twinkle, I love you - shine bright!",
              "twinkling together with all the star friends, hearts and sparkles, Lumi shining the brightest of all",
              ["love", "shine"]),
    ],
    "tags": ["kids songs", "nursery rhymes", "sing along", "dance song for kids", "Lumi",
             "twinkle song", "action song for toddlers", "circle time", "brain break", "kids dance"],
    "hashtags": ["#kids", "#nurseryrhymes", "#kidssongs"],
    "description": ("Twinkle with Lumi the Little Star! Reach up high, wiggle your fingers, clap your hands "
                    "and shine along with Lumi's super-catchy twinkle dance. Sing it, dance it, and do it "
                    "again! A wholesome action song for toddlers and preschoolers from Little Stars - "
                    "subscribe for a new Lumi song every week!"),
    "thumbnail_text": "TWINKLE WITH LUMI!",
    "thumbnail_prompt": (f"{LUMI} doing a happy twinkle star-hands dance with huge bright sparkles and confetti "
                         f"stars, navy night-sky background, glowing, super bright, joyful, child-friendly, no text"),
}


def main() -> None:
    init_db()
    with session_scope() as s:
        ch = s.exec(select(Channel).where(Channel.name == "Little Stars")).first()
        if not ch:
            print("Little Stars channel not found - run seed_kids_catalog.py first")
            return
        existing = s.exec(select(Video).where(Video.channel_id == ch.id,
                                              Video.title == SONG_PLAN["title"])).first()
        if existing:
            meta = dict(existing.meta or {})
            meta["song_plan"] = SONG_PLAN
            meta["flagship"] = True
            existing.meta = meta
            existing.status = VideoStatus.IDEA
            s.add(existing)
            vid = existing.id
            action = "updated"
        else:
            v = Video(channel_id=ch.id, topic=SONG_PLAN["title"], title=SONG_PLAN["title"], fmt="long",
                      status=VideoStatus.IDEA, meta={"song_plan": SONG_PLAN, "flagship": True, "publish": False})
            s.add(v)
            s.flush()
            s.refresh(v)
            vid = v.id
            action = "created"
    print(f"FLAGSHIP {action}: 'Twinkle With Lumi!' -> video id {vid} (channel 'Little Stars')")


if __name__ == "__main__":
    main()
