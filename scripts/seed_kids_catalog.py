"""Launch catalog for the Little Stars channel — 10 Claude-authored Lumi songs.

Every song is hand-written (used VERBATIM via meta['song_plan']), stars the SAME
mascot **Lumi the Little Star** in every scene, and covers an evergreen, high-search
toddler topic. Running this seeds 10 ready-to-render videos (status=idea) and locks
Lumi's reference image on the channel.

  python scripts/seed_kids_catalog.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ASSETS_DIR  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, ChannelStatus, Video, VideoStatus  # noqa: E402
from app.services.lyrics import KID_STYLES  # noqa: E402
from sqlmodel import select  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

LUMI = ("Lumi the little golden star (plump rounded five-point star, glowing golden-yellow body, "
        "huge sparkly eyes, rosy cheeks, tiny happy smile, small stubby arms and legs)")


def sc(line, action, kw):
    return {"line": line, "visual": f"{LUMI} {action}", "keywords": kw}


def mk(title, style_key, theme, lyrics, scenes, thumb_text, thumb_extra, tags_extra):
    return {
        "title": title,
        "style": KID_STYLES.get(style_key, KID_STYLES["nursery"]),
        "theme": theme,
        "lyrics": lyrics,
        "scenes": scenes,
        "tags": ["kids songs", "nursery rhymes", "sing along", "for kids", "toddler songs",
                 "Lumi", "preschool", "kids learning"] + tags_extra,
        "hashtags": ["#kids", "#nurseryrhymes", "#kidssongs"],
        "description": (f"Sing along with Lumi the Little Star! {theme} "
                        f"A bright, wholesome song for toddlers and preschoolers from Little Stars. "
                        f"Subscribe for a new Lumi song every week!"),
        "thumbnail_text": thumb_text,
        "thumbnail_prompt": (f"{LUMI} {thumb_extra}, bright wholesome 2D cartoon, golden-yellow and navy "
                             f"night-sky palette, pastel, cheerful, big friendly, child-friendly, no text"),
    }


_CH = "\nShine with Lumi, you and me,\n"

SONGS = [
    mk("Lumi and the Rainbow", "nursery",
       "Lumi learns all the colors of the rainbow.",
       "[Intro]\nHello friends, it's Lumi here,\nLet's find colors, give a cheer!\n\n"
       "[Chorus]\nRed, orange, yellow, green,\nBlue and purple in between!\nShine with Lumi, you and me,\nColors bright for all to see!\n\n"
       "[Verse]\nRed's an apple, round and sweet,\nOrange pumpkins, what a treat!\nYellow sunshine in the sky,\nGreen grass waving way up high!\n\n"
       "[Chorus]\nRed, orange, yellow, green,\nBlue and purple in between!\nShine with Lumi, you and me,\nColors bright for all to see!\n\n"
       "[Outro]\nWe found colors, one two three,\nThanks for singing here with me!",
       [sc("Hello friends, it's Lumi here!", "waving hello in a sunny meadow as a rainbow appears", ["rainbow", "meadow"]),
        sc("Red, orange, yellow, green!", "dancing under a giant glowing rainbow", ["rainbow", "colors"]),
        sc("Red's an apple, round and sweet,", "holding a big shiny red apple, giggling", ["apple", "red"]),
        sc("Orange pumpkins, what a treat!", "sitting beside a smiling orange pumpkin", ["pumpkin", "orange"]),
        sc("Yellow sunshine in the sky,", "pointing up at a cheerful yellow sun", ["sun", "yellow"]),
        sc("Green grass waving way up high!", "bouncing on green grass with a little green frog", ["grass", "green"]),
        sc("Blue and purple in between!", "floating near blue sky and purple flowers", ["sky", "flowers"]),
        sc("Thanks for singing here with me!", "waving goodbye under a full rainbow with sparkles", ["rainbow", "wave"])],
       "SING THE RAINBOW", "dancing under a huge colorful rainbow",
       ["colors for kids", "rainbow song", "learn colors"]),

    mk("Count With Lumi", "counting",
       "Lumi counts from one to ten with fun friends.",
       "[Intro]\nReady, set, let's count with glee,\nOne to ten with Lumi me!\n\n"
       "[Chorus]\nOne, two, three, now count with me,\nFour, five, six, as easy as can be!\nSeven, eight, nine, and then a ten,\nLet's all count it once again!\n\n"
       "[Verse]\nOne little star up in the night,\nTwo soft clouds so fluffy white,\nThree green hills and four tall trees,\nFive bright flowers in the breeze!\n\n"
       "[Chorus]\nOne, two, three, now count with me,\nFour, five, six, as easy as can be!\nSeven, eight, nine, and then a ten,\nLet's all count it once again!\n\n"
       "[Outro]\nTen big smiles, we're all done,\nCounting numbers sure is fun!",
       [sc("Ready, set, let's count with glee!", "bouncing happily in a starry meadow", ["stars", "count"]),
        sc("One little star up in the night,", "pointing to one twinkling star", ["star", "one"]),
        sc("Two soft clouds so fluffy white,", "floating beside two fluffy clouds", ["clouds", "two"]),
        sc("Three green hills and four tall trees,", "hopping over three green hills by four trees", ["hills", "trees"]),
        sc("Five bright flowers in the breeze!", "smelling five colorful flowers", ["flowers", "five"]),
        sc("Six, seven, eight, we're counting straight,", "counting six butterflies fluttering by", ["butterflies", "count"]),
        sc("Nine and ten, let's count again!", "clapping with nine and ten little fireflies", ["fireflies", "ten"]),
        sc("Counting numbers sure is fun!", "cheering with big number balloons one to ten", ["numbers", "balloons"])],
       "COUNT 1 TO 10", "surrounded by floating numbers one to ten",
       ["counting song", "numbers for kids", "123 song", "learn to count"]),

    mk("Lumi's ABC Song", "abcs",
       "Lumi sings the alphabet from A to Z.",
       "[Intro]\nClap your hands and sing with me,\nLumi's learning A to Z!\n\n"
       "[Chorus]\nA B C and D E F,\nG H I, we're doing our best!\nJ K L and M N O,\nSing with Lumi, here we go!\n\n"
       "[Verse]\nP Q R and S T U,\nLetters bright and shining through,\nV W X and Y and Z,\nNow I know my ABCs!\n\n"
       "[Chorus]\nA B C and D E F,\nG H I, we're doing our best!\nJ K L and M N O,\nSing with Lumi, here we go!\n\n"
       "[Outro]\nABCs from A to Z,\nThank you for singing here with me!",
       [sc("Clap your hands and sing with me!", "clapping beside a big friendly letter A", ["letters", "A"]),
        sc("A B C and D E F,", "hopping along glowing letters A to F", ["alphabet", "letters"]),
        sc("G H I, we're doing our best!", "balancing on letters G H I", ["letters", "G"]),
        sc("J K L and M N O,", "sliding down a rainbow of letters J to O", ["alphabet", "rainbow"]),
        sc("P Q R and S T U,", "pointing to bright letters P to U", ["letters", "P"]),
        sc("V W X and Y and Z,", "cheering at the last letters V to Z", ["letters", "Z"]),
        sc("Now I know my ABCs!", "surrounded by all the alphabet letters", ["alphabet", "abc"]),
        sc("Thank you for singing here with me!", "waving goodbye beside a giant letter Z", ["letters", "wave"])],
       "ABC SONG", "playing among bright alphabet letters A to Z",
       ["abc song", "alphabet song", "learn letters", "phonics"]),

    mk("Shapes With Lumi", "nursery",
       "Lumi finds circles, squares and triangles everywhere.",
       "[Intro]\nLook around, what do you see?\nShapes are fun for you and me!\n\n"
       "[Chorus]\nCircle, square, triangle too,\nShapes are everywhere for you!\nFind them with me, one two three,\nShapes with Lumi, you and me!\n\n"
       "[Verse]\nA circle's round just like the sun,\nA square has four sides, every one,\nA triangle has corners three,\nShapes are hiding, look and see!\n\n"
       "[Chorus]\nCircle, square, triangle too,\nShapes are everywhere for you!\nFind them with me, one two three,\nShapes with Lumi, you and me!\n\n"
       "[Outro]\nShapes are friends for you and me,\nThanks for finding them with me!",
       [sc("Look around, what do you see?", "curiously looking around a tidy playroom", ["shapes", "room"]),
        sc("A circle's round just like the sun,", "holding a big round yellow circle", ["circle", "round"]),
        sc("A square has four sides, every one,", "stacking blue square blocks", ["square", "blocks"]),
        sc("A triangle has corners three,", "balancing a green triangle on its head", ["triangle", "green"]),
        sc("Circle, square, triangle too,", "juggling a circle, square and triangle", ["shapes", "juggle"]),
        sc("Shapes are everywhere for you!", "spotting shapes in houses and trees", ["shapes", "houses"]),
        sc("Find them with me, one two three,", "pointing to three shapes one by one", ["shapes", "count"]),
        sc("Thanks for finding them with me!", "waving beside a happy shape family", ["shapes", "wave"])],
       "LEARN SHAPES", "surrounded by a circle, a square and a triangle",
       ["shapes song", "learn shapes", "circle square triangle"]),

    mk("Lumi on the Farm", "animals",
       "Lumi visits the farm and learns the animal sounds.",
       "[Intro]\nCome along to Lumi's farm,\nFriendly animals full of charm!\n\n"
       "[Chorus]\nMoo and baa and oink and neigh,\nAnimal friends are out to play!\nSing with Lumi on the farm,\nGiving everyone a warm hug-arm!\n\n"
       "[Verse]\nThe cow says moo out in the field,\nThe sheep says baa, so soft and real,\nThe pig says oink down in the mud,\nThe horse says neigh, a friendly thud!\n\n"
       "[Chorus]\nMoo and baa and oink and neigh,\nAnimal friends are out to play!\nSing with Lumi on the farm,\nGiving everyone a warm hug-arm!\n\n"
       "[Outro]\nFarmyard friends, we love you so,\nThanks for singing, off we go!",
       [sc("Come along to Lumi's farm!", "skipping toward a cheerful red barn", ["farm", "barn"]),
        sc("The cow says moo out in the field,", "patting a friendly spotted cow", ["cow", "field"]),
        sc("The sheep says baa, so soft and real,", "cuddling a fluffy white sheep", ["sheep", "fluffy"]),
        sc("The pig says oink down in the mud,", "giggling with a happy pink pig", ["pig", "mud"]),
        sc("The horse says neigh, a friendly thud!", "riding gently on a kind brown horse", ["horse", "ride"]),
        sc("Moo and baa and oink and neigh,", "dancing in a circle with all the animals", ["animals", "dance"]),
        sc("Animal friends are out to play!", "playing with ducks and chicks by a pond", ["ducks", "pond"]),
        sc("Thanks for singing, off we go!", "waving goodbye from the barn door at sunset", ["barn", "wave"])],
       "FARM ANIMALS", "surrounded by happy farm animals at a red barn",
       ["animal sounds", "farm animals song", "animals for kids"]),

    mk("Lumi's Week", "upbeat_pop",
       "Lumi sings the seven days of the week.",
       "[Intro]\nSeven days to laugh and play,\nLet's sing them with Lumi today!\n\n"
       "[Chorus]\nSunday, Monday, Tuesday too,\nWednesday, Thursday, how are you?\nFriday, Saturday, that's the way,\nSeven days to sing and play!\n\n"
       "[Verse]\nMonday we will jump and run,\nTuesday painting, oh what fun,\nWednesday building nice and tall,\nThursday sharing with us all!\n\n"
       "[Chorus]\nSunday, Monday, Tuesday too,\nWednesday, Thursday, how are you?\nFriday, Saturday, that's the way,\nSeven days to sing and play!\n\n"
       "[Outro]\nSeven days go round and round,\nSinging days is such fun sound!",
       [sc("Seven days to laugh and play!", "twirling beside a big colorful calendar", ["calendar", "week"]),
        sc("Sunday, Monday, Tuesday too,", "hopping across three calendar days", ["calendar", "days"]),
        sc("Wednesday, Thursday, how are you?", "waving on Wednesday and Thursday pages", ["calendar", "wave"]),
        sc("Friday, Saturday, that's the way!", "celebrating Friday and Saturday with confetti", ["confetti", "weekend"]),
        sc("Monday we will jump and run,", "jumping and running happily", ["jump", "run"]),
        sc("Tuesday painting, oh what fun,", "painting a colorful picture", ["paint", "fun"]),
        sc("Wednesday building nice and tall,", "stacking tall building blocks", ["blocks", "build"]),
        sc("Singing days is such fun sound!", "dancing as seven day-pages spin around", ["calendar", "dance"])],
       "DAYS OF THE WEEK", "spinning beside a bright seven-day calendar",
       ["days of the week", "week song", "learn the days"]),

    mk("Goodnight Little Lumi", "lullaby",
       "A gentle bedtime lullaby as Lumi gets sleepy.",
       "[Intro]\nThe moon is up, the day is done,\nTime to rest for everyone.\n\n"
       "[Chorus]\nGoodnight, goodnight, little star,\nClose your eyes wherever you are.\nLumi's glowing soft and deep,\nTime for everyone to sleep.\n\n"
       "[Verse]\nThe sleepy clouds drift slow and low,\nThe gentle breeze begins to blow,\nThe little birds are in their nest,\nNow it's time for cozy rest.\n\n"
       "[Chorus]\nGoodnight, goodnight, little star,\nClose your eyes wherever you are.\nLumi's glowing soft and deep,\nTime for everyone to sleep.\n\n"
       "[Outro]\nSweet dreams, sweet dreams, off you go,\nLumi's love will softly glow.",
       [sc("The moon is up, the day is done,", "yawning softly under a big smiling moon", ["moon", "night"]),
        sc("Goodnight, goodnight, little star,", "floating gently among soft twinkling stars", ["stars", "night"]),
        sc("Close your eyes wherever you are,", "snuggling into a fluffy cloud bed", ["cloud", "sleep"]),
        sc("Lumi's glowing soft and deep,", "glowing softly like a warm nightlight", ["glow", "night"]),
        sc("The sleepy clouds drift slow and low,", "drifting past slow sleepy clouds", ["clouds", "sleepy"]),
        sc("The little birds are in their nest,", "watching little birds tucked in a nest", ["birds", "nest"]),
        sc("Now it's time for cozy rest,", "hugging a tiny soft blue blanket", ["blanket", "cozy"]),
        sc("Sweet dreams, sweet dreams, off you go,", "closing its eyes with a gentle content smile", ["sleep", "dream"])],
       "BEDTIME LULLABY", "sleepy and cozy under a soft crescent moon with a blanket",
       ["bedtime song", "lullaby", "sleep music for kids", "twinkle twinkle"]),

    mk("Lumi Says Please", "nursery",
       "Lumi learns good manners — please, thank you and sharing.",
       "[Intro]\nKind and gentle, that's the way,\nLumi has good words to say!\n\n"
       "[Chorus]\nPlease and thank you, kind and true,\nThat's what Lumi likes to do!\nShare a smile and lend a hand,\nBeing kind is oh so grand!\n\n"
       "[Verse]\nIf you'd like a turn to play,\nSay 'please' in the kindest way,\nWhen a friend has helped you out,\n'Thank you' is what it's about!\n\n"
       "[Chorus]\nPlease and thank you, kind and true,\nThat's what Lumi likes to do!\nShare a smile and lend a hand,\nBeing kind is oh so grand!\n\n"
       "[Outro]\nKindness grows when it is shared,\nThanks for showing that you cared!",
       [sc("Kind and gentle, that's the way!", "smiling kindly with a friend", ["kind", "friends"]),
        sc("Please and thank you, kind and true,", "saying please with a polite little bow", ["please", "polite"]),
        sc("That's what Lumi likes to do!", "nodding happily with a warm smile", ["smile", "kind"]),
        sc("Share a smile and lend a hand,", "helping a friend up with a gentle hand", ["help", "share"]),
        sc("If you'd like a turn to play,", "kindly waiting and sharing a toy", ["share", "toy"]),
        sc("'Thank you' is what it's about!", "saying thank you and giving a hug", ["thankyou", "hug"]),
        sc("Being kind is oh so grand!", "sharing a basket of fruit with friends", ["share", "friends"]),
        sc("Thanks for showing that you cared!", "waving warmly with happy friends", ["friends", "wave"])],
       "PLEASE & THANK YOU", "sharing kindly and smiling with little friends",
       ["manners song", "please and thank you", "good manners for kids", "kindness"]),

    mk("Wash With Lumi", "upbeat_pop",
       "A fun song about washing your hands and staying clean.",
       "[Intro]\nLittle hands get dirty too,\nHere's the thing that we should do!\n\n"
       "[Chorus]\nScrub-a-dub, wash your hands,\nSoapy bubbles, that's the plan!\nRub them, rinse them, nice and clean,\nCleanest hands you've ever seen!\n\n"
       "[Verse]\nWater on and soap up high,\nBubbles dancing, my oh my,\nIn between and all around,\nWash until they're squeaky-sound!\n\n"
       "[Chorus]\nScrub-a-dub, wash your hands,\nSoapy bubbles, that's the plan!\nRub them, rinse them, nice and clean,\nCleanest hands you've ever seen!\n\n"
       "[Outro]\nClean and happy, off we go,\nThanks for washing, now you know!",
       [sc("Little hands get dirty too!", "looking at its little hands by a sink", ["hands", "sink"]),
        sc("Scrub-a-dub, wash your hands,", "scrubbing with lots of soapy bubbles", ["soap", "bubbles"]),
        sc("Soapy bubbles, that's the plan!", "giggling among floating soap bubbles", ["bubbles", "wash"]),
        sc("Water on and soap up high,", "turning on the tap with a splash", ["water", "tap"]),
        sc("Bubbles dancing, my oh my,", "dancing with bubbles in the air", ["bubbles", "dance"]),
        sc("Rub them, rinse them, nice and clean,", "rinsing clean hands under the water", ["rinse", "clean"]),
        sc("Cleanest hands you've ever seen!", "showing sparkly clean happy hands", ["clean", "sparkle"]),
        sc("Thanks for washing, now you know!", "drying hands with a fluffy towel, waving", ["towel", "wave"])],
       "WASH YOUR HANDS", "scrubbing happily with soapy bubbles at a sink",
       ["wash your hands song", "healthy habits", "good habits for kids"]),

    mk("Lumi and the Weather", "nursery",
       "Lumi explores sunny, rainy and windy weather.",
       "[Intro]\nLook outside, what do you see?\nWeather fun for you and me!\n\n"
       "[Chorus]\nSunny, rainy, windy day,\nClouds roll by, then sun comes out to play!\nWhat's the weather? Look and see,\nSing the weather with Lumi!\n\n"
       "[Verse]\nThe sun is warm and bright and round,\nThe rain goes pitter-patter down,\nThe wind will whoosh and swirl the leaves,\nThen a rainbow through the trees!\n\n"
       "[Chorus]\nSunny, rainy, windy day,\nClouds roll by, then sun comes out to play!\nWhat's the weather? Look and see,\nSing the weather with Lumi!\n\n"
       "[Outro]\nEvery day a brand new sky,\nThanks for singing, wave bye-bye!",
       [sc("Look outside, what do you see?", "peeking out a round window at the sky", ["window", "weather"]),
        sc("The sun is warm and bright and round,", "basking under a warm bright sun", ["sun", "warm"]),
        sc("The rain goes pitter-patter down,", "splashing in puddles under tiny raindrops", ["rain", "puddle"]),
        sc("The wind will whoosh and swirl the leaves,", "spinning as the wind swirls colorful leaves", ["wind", "leaves"]),
        sc("Then a rainbow through the trees!", "smiling at a rainbow over the trees", ["rainbow", "trees"]),
        sc("Sunny, rainy, windy day,", "holding a little umbrella as clouds roll by", ["umbrella", "clouds"]),
        sc("What's the weather? Look and see,", "pointing to a sun, cloud and rainbow", ["weather", "sky"]),
        sc("Thanks for singing, wave bye-bye!", "waving under a bright sky with a rainbow", ["rainbow", "wave"])],
       "WHAT'S THE WEATHER?", "under a sun, a cloud and a rainbow with a little umbrella",
       ["weather song", "sunny rainy windy", "weather for kids"]),
]


def ensure_channel() -> int:
    with session_scope() as s:
        ch = s.exec(select(Channel).where(Channel.name == "Little Stars")).first()
        if ch is None:
            ch = Channel(name="Little Stars", niche="Kids Songs & Nursery Rhymes",
                         kind="kids_song", default_voice="en-US-AnaNeural",
                         status=ChannelStatus.EXPERIMENTAL,
                         visual_style=("bright 2D cartoon, soft rounded shapes, golden-yellow and navy "
                                       "night-sky palette, thick clean outlines, gentle glow, cozy, pastel"),
                         settings={"kids_style": "nursery", "kids_scenes": 8})
            s.add(ch)
            s.flush()
            s.refresh(ch)
        # lock Lumi: cast description + the hero reference image (free anchor for Vidu)
        d = dict(ch.settings or {})
        d["mascot_name"] = "Lumi"
        d.setdefault("kids_style", "nursery")
        d.setdefault("kids_scenes", 8)
        hero = ROOT / "data" / "_lumi_hero.png"
        ref = ASSETS_DIR / f"channel_{ch.id}_cast.png"
        if hero.exists():
            try:
                shutil.copyfile(hero, ref)
                d["character_ref"] = str(ref)
            except Exception:
                pass
        if not d.get("characters"):
            d["characters"] = LUMI
        ch.settings = d
        s.add(ch)
        return ch.id


def seed_videos(channel_id: int) -> list[int]:
    created = []
    with session_scope() as s:
        existing = {v.title for v in s.exec(select(Video).where(Video.channel_id == channel_id)).all()}
        for song in SONGS:
            if song["title"] in existing:
                continue
            v = Video(channel_id=channel_id, topic=song["title"], title=song["title"], fmt="long",
                      status=VideoStatus.IDEA, meta={"song_plan": song, "publish": False})
            s.add(v)
            s.flush()
            s.refresh(v)
            created.append(v.id)
    return created


def main() -> None:
    init_db()
    cid = ensure_channel()
    ids = seed_videos(cid)
    print(f"Little Stars channel id={cid}  |  Lumi locked  |  {len(SONGS)} songs in catalog")
    print(f"created {len(ids)} new song videos: {ids}")
    for sng in SONGS:
        print(f"  • {sng['title']}")


if __name__ == "__main__":
    main()
