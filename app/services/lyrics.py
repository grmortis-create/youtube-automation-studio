"""lyrics — kid-safe SONG + scene-plan helpers (pure Python, stdlib only).

For a faceless kids-songs + animation channel. NO network, NO LLM calls here:
this module only BUILDS the prompt the pipeline sends to its LLM, provides a
deterministic singable fallback when no LLM is available, and converts a song
"plan" into the pipeline's standard section contract
``{heading, narration, visual_prompt, broll_keywords, seconds}``.

A ``channel`` is duck-typed: it MAY expose ``.name``, ``.niche``,
``.visual_style`` and ``.settings`` (a dict). Everything is read defensively.
"""
from __future__ import annotations

import re
import textwrap

# Rich Suno-style musical descriptors, one per kid-friendly mood. Each is
# distinct, singable, and safe to drop straight into a music-gen "style" field.
KID_STYLES: dict[str, str] = {
    "nursery": "happy upbeat children's nursery rhyme, ukulele, glockenspiel, hand claps, "
               "cheerful kids choir, major key, ~95 bpm, wholesome, clear vocals",
    "lullaby": "soft gentle lullaby, slow tempo, music box, warm felt piano, breathy hush vocals, "
               "dreamy pads, major key, ~60 bpm, soothing, tender",
    "counting": "bouncy counting song for kids, plucky marimba, playful tuba bassline, finger snaps, "
                "call-and-response kids vocals, major key, ~100 bpm, clear and catchy",
    "abcs": "sing-along alphabet song, bright acoustic guitar, claps, friendly xylophone, "
            "sunny kids choir, major key, ~92 bpm, simple, memorable, educational",
    "animals": "fun barnyard animal song, banjo, honky-tonk piano, kazoo, silly animal sound effects, "
               "giggly kids vocals, major key, ~108 bpm, playful, energetic",
    "upbeat_pop": "joyful kids pop, four-on-the-floor beat, bright synth bells, claps, bubbly bass, "
                  "big sing-along chorus, major key, ~118 bpm, modern, danceable, wholesome",
}
DEFAULT_STYLE = "nursery"

_DEFAULT_CHARACTERS = ("Lulu the curious bunny and Bo the giggly bear, soft rounded 2D cartoon "
                       "characters, bright pastel colors, big friendly eyes, simple shapes")
_FRIENDLY_SCENES = [
    ("a sunny green meadow with big smiling flowers", ["meadow", "flowers"]),
    ("a cozy treehouse with warm glowing windows", ["treehouse", "window"]),
    ("a gentle blue stream with round shiny pebbles", ["stream", "pebbles"]),
    ("a fluffy cloud playground floating in a soft sky", ["cloud", "sky"]),
    ("a friendly garden full of bouncing butterflies", ["garden", "butterfly"]),
    ("a starry bedtime sky with a smiling moon", ["stars", "moon"]),
    ("a colorful rainbow bridge over rolling hills", ["rainbow", "hills"]),
    ("a happy little town with tidy candy-colored houses", ["town", "houses"]),
]


def _norm_style(style: str) -> str:
    s = (style or "").strip().lower()
    return s if s in KID_STYLES else DEFAULT_STYLE


def _settings(channel=None) -> dict:
    return getattr(channel, "settings", None) or {}


def _clean_topic(topic: str) -> str:
    t = re.sub(r"\s+", " ", (topic or "").strip()) or "our happy day"
    return t.rstrip("?.!").strip() or "our happy day"


def character_sheet(channel=None) -> str:
    """Recurring cast string, kept identical across every scene for consistency."""
    chars = _settings(channel).get("characters")
    if chars and str(chars).strip():
        return str(chars).strip()
    return _DEFAULT_CHARACTERS


def song_system() -> str:
    return textwrap.dedent(
        """\
        You are an expert children's songwriter and animation director. You write
        original songs and matching animation plans for very young kids (ages 2-6).
        Your songs are simple, short, highly repetitive, positive and gently
        educational, with easy everyday words a toddler can sing along to and ONE
        memorable chorus that repeats. Everything you create is completely SAFE and
        age-appropriate: absolutely no scary, dark, violent, sad-ending, romantic,
        or otherwise inappropriate content — only warm, wholesome, encouraging fun.
        You always keep the same friendly characters consistent from scene to scene."""
    )


def song_prompt(topic: str, *, channel=None, n_scenes: int = 8, style: str = DEFAULT_STYLE) -> str:
    n = max(1, int(n_scenes))
    topic = _clean_topic(topic)
    cast = character_sheet(channel)
    seed_style = KID_STYLES[_norm_style(style)]
    name = getattr(channel, "name", "") or "a kids channel"
    return textwrap.dedent(
        f"""\
        Write an ORIGINAL, kid-safe sing-along song AND a matching animation scene
        plan about: "{topic}" for {name}.

        Output STRICT JSON ONLY — no markdown, no commentary, no code fences. Use
        EXACTLY these keys:
          "title": short playful song title (Title Case).
          "style": musical-style words for a music generator. Start from and stay
                   consistent with: "{seed_style}".
          "theme": one friendly sentence describing the song's wholesome idea.
          "lyrics": the FULL singable song as text, using section tags
                    [Intro] [Verse] [Chorus] [Bridge] [Outro], with the SAME short
                    [Chorus] repeated at least twice. Simple, repetitive, positive,
                    easy words; clearly mention "{topic}".
          "scenes": EXACTLY {n} items, each an object
                    {{"line": one sung line or short couplet from the song,
                      "visual": a concrete, colorful animation description that
                                INCLUDES the recurring characters,
                      "keywords": [exactly 2 simple nouns]}}.
          "tags": 8 short search tags (lowercase).
          "hashtags": exactly 3 — MUST include "#kids" and "#nurseryrhymes".
          "description": a warm 2-3 sentence YouTube description.
          "thumbnail_text": <= 4 words, UPPERCASE, playful.
          "thumbnail_prompt": a bright, wholesome cartoon thumbnail image prompt
                              (no text in the image).

        Weave these EXACT recurring characters through EVERY scene so they look the
        same each time: {cast}.

        Keep ALL content wholesome and age-appropriate for ages 2-6: nothing scary,
        sad, violent, or romantic. Produce exactly {n} scenes that follow the song
        in order. Return ONLY the JSON object."""
    )


def template_song(topic: str, *, channel=None, n_scenes: int = 8, style: str = DEFAULT_STYLE) -> dict:
    """Deterministic, genuinely singable fallback with the same dict shape."""
    n = max(1, int(n_scenes))
    raw = _clean_topic(topic)
    low = raw.lower()
    Title = raw[:1].upper() + raw[1:]
    cast = character_sheet(channel)
    chorus = (f"[Chorus]\n{Title}, {low}, hooray hooray!\n"
              f"{Title}, {low}, let's sing and play!\n"
              f"Clap your hands and stomp your feet,\n"
              f"{low} is oh so sweet!")
    lyrics = "\n\n".join([
        "[Intro]\nLa la la, come along with me,\nLet's all sing so happily!",
        f"[Verse]\nHere we go with {low} today,\nLearning, smiling all the way.\n"
        f"Friends together, big and small,\nWe can do it, one and all!",
        chorus,
        f"[Verse]\nUp and down and round we go,\n{Title} helps our friendship grow.\n"
        f"Wave hello and give a cheer,\nEveryone is welcome here!",
        chorus,
        f"[Bridge]\nIf you're happy, sing it loud,\n{Title} makes us oh so proud!",
        chorus,
        "[Outro]\nLa la la, our song is done,\nThanks for sharing in the fun!",
    ])

    lines = [
        f"Here we go with {low} today,",
        f"{Title}, {low}, hooray hooray!",
        f"Friends together, big and small,",
        f"{Title} helps our friendship grow.",
        f"Clap your hands and stomp your feet,",
        f"Wave hello and give a cheer,",
        f"If you're happy, sing it loud,",
        f"Thanks for sharing in the fun!",
    ]
    scenes = []
    for i in range(n):
        place, kws = _FRIENDLY_SCENES[i % len(_FRIENDLY_SCENES)]
        scenes.append({
            "line": lines[i % len(lines)],
            "visual": f"{cast}, smiling and waving in {place}, celebrating {low}",
            "keywords": list(kws),
        })

    return {
        "title": f"The {Title} Song",
        "style": KID_STYLES[_norm_style(style)],
        "theme": f"A cheerful, wholesome sing-along that helps little ones learn about {low}.",
        "lyrics": lyrics,
        "scenes": scenes,
        "tags": ["kids song", "nursery rhyme", "sing along", "for kids", "toddler",
                 "kids music", low, "children song"],
        "hashtags": ["#kids", "#nurseryrhymes", "#kidssong"],
        "description": (f"Sing along to The {Title} Song! A fun, gentle tune all about {low}, "
                        f"with {cast.split(',')[0]} and friends. Perfect for toddlers and preschoolers."),
        "thumbnail_text": " ".join(raw.upper().split()[:4]) or "SING ALONG",
        "thumbnail_prompt": (f"bright wholesome 2D cartoon, {cast}, happily celebrating {low}, "
                             f"pastel colors, cheerful, child-friendly, no text"),
    }


def _scene_seconds(line: str) -> float:
    return max(2.0, round(len((line or "").split()) / 2.2, 1))


def _lines_from_lyrics(plan: dict) -> list[str]:
    out = []
    for ln in (plan.get("lyrics", "") or "").splitlines():
        ln = ln.strip()
        if ln and not re.fullmatch(r"\[.*\]", ln):
            out.append(ln)
    return out


def to_sections(plan: dict, channel=None) -> list[dict]:
    """Map a song plan's scenes onto the pipeline's standard section dicts."""
    cast = character_sheet(channel)
    scenes = (plan or {}).get("scenes") or []
    if not scenes:
        scenes = [{"line": ln, "visual": ln, "keywords": []} for ln in _lines_from_lyrics(plan or {})]

    sections = []
    for i, sc in enumerate(scenes):
        sc = sc if isinstance(sc, dict) else {}
        line = str(sc.get("line") or "")
        visual = str(sc.get("visual") or line or "a cheerful cartoon scene")
        kws = sc.get("keywords") if isinstance(sc.get("keywords"), list) else []
        sections.append({
            "heading": f"Scene {i + 1}",
            "narration": line,
            "visual_prompt": f"{visual}, {cast}, 2D cartoon animation, bright, smooth, "
                             f"child-friendly, no text",
            "broll_keywords": kws or [],
            "seconds": _scene_seconds(line),
        })
    return sections


def full_lyrics(plan: dict) -> str:
    plan = plan or {}
    if plan.get("lyrics"):
        return plan["lyrics"]
    return "\n".join(sc.get("line", "") for sc in (plan.get("scenes") or []) if isinstance(sc, dict))
