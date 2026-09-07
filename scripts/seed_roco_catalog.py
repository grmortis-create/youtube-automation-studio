"""Re-engineer the Little Stars catalog around ROCO THE DINO — every song built
on the viral formula: a named, chantable hook (Roco + rawr/stomp), the recurring
sonic-logo tag "Roco, Roco, rawr-rawr-RAWR!", accumulation, call-and-response, a
built-in stomp dance, counting cues and 'cognitive-itch' incongruities.

Locks Roco as the channel mascot (cast + reference image), clears the old idea-stage
songs, and seeds 11 engineered songs (1 flagship + 10 evergreen topics).

  python scripts/seed_roco_catalog.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import ASSETS_DIR  # noqa: E402
from app.db import init_db, session_scope  # noqa: E402
from app.models import Channel, ChannelStatus, Video, VideoStatus  # noqa: E402
from sqlmodel import select  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

ROCO = ("Roco the baby dinosaur (round chubby teal-green dino with a sunny-yellow tummy, big sparkly "
        "eyes, rosy cheeks, tiny friendly smile, small star-shaped back spikes, a tiny star on its cheek, "
        "stubby legs)")

DANCE = ("high-energy children's dino dance-pop, ~116 bpm, big stompy drums, hand claps, bright marimba, "
         "bouncy synth bass, huge call-and-response kids choir, ultra-catchy repeated hook, playful "
         "dinosaur roars, major key, danceable, wholesome, clear vocals")
GENTLE = ("soft gentle dino lullaby, slow tempo, music box and warm felt piano, dreamy pads, tender kids "
          "choir, hushed playful roars, major key, ~64 bpm, soothing, tender")


def sc(line, action, kw):
    return {"line": line, "visual": f"{ROCO} {action}", "keywords": kw}


def song(slug, title, style, theme, lyrics, scenes, thumb_text, thumb_extra, tags_extra):
    return {"slug": slug, "plan": {
        "title": title, "style": style, "theme": theme, "lyrics": lyrics, "scenes": scenes,
        "tags": (["kids songs", "nursery rhymes", "sing along", "Roco", "dinosaur song",
                  "dino for kids", "toddler songs", "preschool"] + tags_extra),
        "hashtags": ["#kids", "#nurseryrhymes", "#kidssongs"],
        "description": (f"Sing and stomp along with Roco the Dino! {theme} A super-catchy, wholesome dino "
                        f"song for toddlers and preschoolers from Little Stars - subscribe for a new Roco "
                        f"song every week!"),
        "thumbnail_text": thumb_text,
        "thumbnail_prompt": (f"{ROCO} {thumb_extra}, bright wholesome soft 3D Pixar-style cartoon, teal and "
                             f"golden palette, navy starry background, joyful, big friendly, child-friendly, no text"),
    }}


SONGS = [
    song("flagship", "Stomp With Roco!", DANCE,
         "Roco's signature stomp-and-roar dance - the song that defines the channel!",
         "[Intro]\nHello, hello, it's Roco time!\nStomp your feet and start to shine!\n\n"
         "[Chorus]\nStomp, stomp, Roco - rawr, rawr, rawr!\nStomp, stomp, Roco - you're a superstar!\n"
         "Stomp, stomp, Roco - rawr, rawr, rawr!\nStomp it out and ROAR - that's what you are!\n\n"
         "[Verse 1]\nBig feet up and big feet down,\nStompy dino all around!\nCan you stomp? (Stomp, stomp!)\nCan you roar? (RAWR!)\n\n"
         "[Chorus]\nStomp, stomp, Roco - rawr, rawr, rawr!\nStomp, stomp, Roco - you're a superstar!\n\n"
         "[Verse 2]\nClap your hands and wiggle your tail,\nStompin' dino down the trail!\nCan you clap? (Clap, clap!)\nCan you roar? (RAWR!)\n\n"
         "[Bridge]\nRoco, Roco, rawr-rawr-RAWR!\nRoco, Roco, here we are!\nReady? Freeze... and... ROAR!\n\n"
         "[Final Chorus]\nStomp, stomp, Roco - rawr, rawr, rawr!\nStomp, stomp, Roco - you're a superstar!\n\n"
         "[Outro]\nYou're a dino superstar -\nRoco loves you, rawr-rawr-RAWR!",
         [sc("Hello, hello, it's Roco time!", "popping up with a big stomp and a dust puff in a sunny dino valley with stars", ["hello", "stomp"]),
          sc("Stomp, stomp, Roco - rawr, rawr, rawr!", "doing a big stomp dance with sparkles and a huge grin", ["stomp", "dance"]),
          sc("Big feet up and big feet down!", "stomping its big feet as little dino friends copy", ["feet", "friends"]),
          sc("Can you roar? RAWR!", "doing a cute big roar while friends roar back", ["roar", "friends"]),
          sc("Clap your hands and wiggle your tail!", "clapping and happily wiggling its tail", ["clap", "tail"]),
          sc("Roco, Roco, rawr-rawr-RAWR!", "marching and stomping in a line with friends", ["march", "friends"]),
          sc("Ready? Freeze... and... ROAR!", "frozen in a fun pose then a big joyful roar", ["freeze", "roar"]),
          sc("Roco loves you, rawr-rawr-RAWR!", "waving with all its friends, hearts and stars around", ["love", "wave"])],
         "STOMP WITH ROCO!", "mid stomp-dance with a big roar and sparkles",
         ["dino dance", "stomp song", "action song for toddlers", "brain break", "circle time"]),

    song("colors", "Roco's Color Stomp", DANCE,
         "Roco stomps through all the colors of the rainbow.",
         "[Intro]\nStomp along with Roco, here we go,\nFind the colors, high and low!\n\n"
         "[Chorus]\nRed and orange, yellow, green,\nBlue and purple - best you've seen!\nStomp the colors, one-two-three,\nRawr with Roco, you and me!\n\n"
         "[Verse 1]\nRed's an apple - stomp, stomp, rawr!\nOrange pumpkin - there you are!\nYellow sunshine way up high,\nGreen grass waving to the sky!\n\n"
         "[Chorus]\nRed and orange, yellow, green,\nBlue and purple - best you've seen!\nStomp the colors, one-two-three,\nRawr with Roco, you and me!\n\n"
         "[Verse 2]\nBlue's the sky so big and wide,\nPurple flowers side by side!\nRoco, Roco, rawr-rawr-RAWR -\nColors shining near and far!\n\n"
         "[Outro]\nWe stomped the colors, one-two-three,\nRawr with Roco - that's the key!",
         [sc("Stomp along with Roco, here we go!", "stomping into a bright meadow as a rainbow appears", ["rainbow", "meadow"]),
          sc("Stomp the colors, one-two-three!", "doing a color stomp dance with rainbow sparkles", ["colors", "dance"]),
          sc("Red's an apple - stomp, stomp, rawr!", "stomping beside a big shiny red apple", ["apple", "red"]),
          sc("Orange pumpkin - there you are!", "hugging a smiling orange pumpkin", ["pumpkin", "orange"]),
          sc("Yellow sunshine way up high!", "pointing up at a cheerful yellow sun", ["sun", "yellow"]),
          sc("Green grass waving to the sky!", "bouncing on green grass with a little green frog", ["grass", "green"]),
          sc("Blue's the sky, purple flowers side by side!", "between a blue sky and purple flowers", ["sky", "flowers"]),
          sc("Rawr with Roco - that's the key!", "waving under a full rainbow with all the colors", ["rainbow", "wave"])],
         "ROCO'S COLOR STOMP", "stomping under a giant rainbow with colorful sparkles",
         ["colors for kids", "rainbow song", "learn colors"]),

    song("counting", "Count With Roco", DANCE,
         "Roco stomps and counts all the way from one to ten.",
         "[Intro]\nOne to ten, let's stomp and count,\nRoco's ready - dino style!\n\n"
         "[Chorus]\nOne, two, three, rawr with me,\nFour, five, six, as easy as can be!\nSeven, eight, nine, and then a ten,\nStomp and count it once again!\n\n"
         "[Verse 1]\nOne little dino stomps the ground (stomp!),\nTwo little dinos turn around,\nThree and four go marching by,\nFive little dinos reach the sky!\n\n"
         "[Chorus]\nOne, two, three, rawr with me,\nFour, five, six, as easy as can be!\nSeven, eight, nine, and then a ten,\nStomp and count it once again!\n\n"
         "[Verse 2]\nSix and seven, stomp some more,\nEight and nine, let's hear you roar!\nTen big stomps and ten big rawrs -\nCounting dinos, you are stars!\n\n"
         "[Outro]\nOne to ten, we counted true,\nRoco loves to count with you!",
         [sc("One to ten, let's stomp and count!", "getting ready to count in a starry dino valley", ["count", "stars"]),
          sc("One, two, three, rawr with me!", "stomping out the numbers one-two-three with friends", ["numbers", "dance"]),
          sc("One little dino stomps the ground!", "one Roco stomping with a big dust puff", ["one", "stomp"]),
          sc("Two little dinos turn around!", "two little dinos spinning happily", ["two", "friends"]),
          sc("Three and four go marching by!", "three and four dinos marching past", ["three", "march"]),
          sc("Five little dinos reach the sky!", "five little dinos reaching up high", ["five", "sky"]),
          sc("Ten big stomps and ten big rawrs!", "ten dinos roaring and stomping together", ["ten", "roar"]),
          sc("Roco loves to count with you!", "waving beside big number balloons one to ten", ["numbers", "balloons"])],
         "COUNT WITH ROCO", "surrounded by floating numbers one to ten, mid stomp",
         ["counting song", "numbers for kids", "123 song", "learn to count"]),

    song("abcs", "Roco's ABC Roar", DANCE,
         "Roco roars and stomps through the whole alphabet.",
         "[Intro]\nA to Z with Roco, yeah,\nRoar the letters everywhere!\n\n"
         "[Chorus]\nA B C and D E F,\nRoar with Roco, do your best!\nG H I and J K L,\nStomp the letters, ring the bell!\n\n"
         "[Verse 1]\nM N O and P Q R,\nLetters shining like a star!\nS T U and V you see,\nRoco's learning A-B-Cs!\n\n"
         "[Chorus]\nA B C and D E F,\nRoar with Roco, do your best!\nG H I and J K L,\nStomp the letters, ring the bell!\n\n"
         "[Verse 2]\nW X and Y and Z,\nNow I know my A-B-Cs!\nRoco, Roco, rawr-rawr-RAWR -\nLetter dino superstar!\n\n"
         "[Outro]\nA to Z, we roared them through,\nRoco loves to spell with you!",
         [sc("A to Z with Roco, yeah!", "clapping beside a big friendly letter A", ["letters", "A"]),
          sc("A B C and D E F!", "hopping along glowing letters A to F", ["alphabet", "letters"]),
          sc("G H I and J K L!", "balancing happily on letters G to L", ["letters", "G"]),
          sc("M N O and P Q R!", "sliding down a rainbow of letters", ["alphabet", "rainbow"]),
          sc("S T U and V you see!", "pointing to bright letters S to V", ["letters", "S"]),
          sc("W X and Y and Z!", "cheering at the last letters W to Z", ["letters", "Z"]),
          sc("Now I know my A-B-Cs!", "surrounded by all the alphabet letters", ["alphabet", "abc"]),
          sc("Roco loves to spell with you!", "waving goodbye beside a giant letter Z", ["letters", "wave"])],
         "ROCO'S ABC ROAR", "roaring happily among bright alphabet letters",
         ["abc song", "alphabet song", "learn letters", "phonics"]),

    song("shapes", "Shape Stomp With Roco", DANCE,
         "Roco stomps around finding circles, squares and triangles.",
         "[Intro]\nLook around with Roco, see,\nShapes are stomping, one-two-three!\n\n"
         "[Chorus]\nCircle, square, triangle too,\nStomp the shapes with Roco - rawr for you!\nFind them high and find them low,\nShapes with Roco - here we go!\n\n"
         "[Verse 1]\nCircle's round just like the sun,\nSquare has four sides, every one,\nTriangle has corners three,\nStomp the shapes with Roco and me!\n\n"
         "[Chorus]\nCircle, square, triangle too,\nStomp the shapes with Roco - rawr for you!\nFind them high and find them low,\nShapes with Roco - here we go!\n\n"
         "[Verse 2]\nShapes in houses, shapes in trees,\nShapes are dancing in the breeze!\nRoco, Roco, rawr-rawr-RAWR -\nShape-tastic dinosaur!\n\n"
         "[Outro]\nCircle, square and triangle,\nRoco found them, rawr - that's all!",
         [sc("Look around with Roco, see!", "curiously looking around a tidy dino playroom", ["shapes", "room"]),
          sc("Circle's round just like the sun!", "holding a big round yellow circle", ["circle", "round"]),
          sc("Square has four sides, every one!", "stacking blue square blocks", ["square", "blocks"]),
          sc("Triangle has corners three!", "balancing a green triangle on its head", ["triangle", "green"]),
          sc("Stomp the shapes with Roco - rawr!", "stomping happily among shapes", ["shapes", "stomp"]),
          sc("Shapes in houses, shapes in trees!", "spotting shapes in houses and trees", ["shapes", "houses"]),
          sc("Shapes are dancing in the breeze!", "twirling with floating shapes", ["shapes", "dance"]),
          sc("Roco found them, rawr - that's all!", "waving beside a happy shape family", ["shapes", "wave"])],
         "SHAPE STOMP", "stomping among a circle, a square and a triangle",
         ["shapes song", "learn shapes", "circle square triangle"]),

    song("animals", "Roco's Animal Roar", DANCE,
         "Roco visits the farm and roars back at every animal sound.",
         "[Intro]\nDown on the farm with Roco, yeah,\nAnimal sounds are everywhere!\n\n"
         "[Chorus]\nThe cow says moo, the duck says quack,\nThe sheep says baa, now roar right back!\nMoo and quack and baa - and then,\nA great big Roco RAWR again!\n\n"
         "[Verse 1]\nPiggy says oink in the mud (oink oink!),\nHorse says neigh - a friendly thud!\nRoco listens, one-two-three,\nThen he roars for all to see - RAWR!\n\n"
         "[Chorus]\nThe cow says moo, the duck says quack,\nThe sheep says baa, now roar right back!\nMoo and quack and baa - and then,\nA great big Roco RAWR again!\n\n"
         "[Verse 2]\nEvery animal, big and small,\nRoco loves them, one and all!\nRoco, Roco, rawr-rawr-RAWR -\nFriendliest dino by far!\n\n"
         "[Outro]\nMoo and quack and baa and rawr,\nRoco loves you - that's for sure!",
         [sc("Down on the farm with Roco, yeah!", "skipping toward a cheerful red barn", ["farm", "barn"]),
          sc("The cow says moo!", "patting a friendly spotted cow", ["cow", "moo"]),
          sc("The duck says quack!", "giggling with a little yellow duck", ["duck", "quack"]),
          sc("The sheep says baa, now roar right back!", "cuddling a fluffy sheep then a happy roar", ["sheep", "roar"]),
          sc("Piggy says oink in the mud!", "playing with a happy pink pig in the mud", ["pig", "mud"]),
          sc("Horse says neigh - a friendly thud!", "trotting beside a kind brown horse", ["horse", "neigh"]),
          sc("A great big Roco RAWR again!", "doing a big friendly roar with all the animals", ["roar", "animals"]),
          sc("Roco loves you - that's for sure!", "waving goodbye from the barn at sunset", ["barn", "wave"])],
         "ROCO'S ANIMAL ROAR", "roaring happily among farm animals at a red barn",
         ["animal sounds", "farm animals song", "animals for kids"]),

    song("days", "Roco's Dino Week", DANCE,
         "Roco stomps through all seven days of the week.",
         "[Intro]\nSeven days to stomp and play,\nRoco's counting every day!\n\n"
         "[Chorus]\nSunday, Monday, Tuesday too,\nWednesday, Thursday, rawr with you!\nFriday, Saturday - stomp and say,\nSeven dino days, hooray!\n\n"
         "[Verse 1]\nMonday Roco jumps and runs,\nTuesday painting, oh what fun,\nWednesday building big and tall,\nThursday sharing with us all!\n\n"
         "[Chorus]\nSunday, Monday, Tuesday too,\nWednesday, Thursday, rawr with you!\nFriday, Saturday - stomp and say,\nSeven dino days, hooray!\n\n"
         "[Verse 2]\nFriday dancing, stomp-stomp-stomp,\nSaturday a happy romp,\nSunday rest and start anew -\nRoco, Roco, rawr for you!\n\n"
         "[Outro]\nSeven days go round and round,\nStompin' days is the best sound!",
         [sc("Seven days to stomp and play!", "twirling beside a big colorful calendar", ["calendar", "week"]),
          sc("Sunday, Monday, Tuesday too!", "stomping across three calendar days", ["calendar", "days"]),
          sc("Wednesday, Thursday, rawr with you!", "roaring on the Wednesday and Thursday pages", ["calendar", "roar"]),
          sc("Friday, Saturday - stomp and say!", "celebrating the weekend with confetti", ["confetti", "weekend"]),
          sc("Monday Roco jumps and runs!", "jumping and running happily", ["jump", "run"]),
          sc("Tuesday painting, oh what fun!", "painting a colorful picture", ["paint", "fun"]),
          sc("Wednesday building big and tall!", "stacking tall blocks", ["blocks", "build"]),
          sc("Stompin' days is the best sound!", "dancing as seven day-pages spin around", ["calendar", "dance"])],
         "ROCO'S DINO WEEK", "stomping beside a bright seven-day calendar",
         ["days of the week", "week song", "learn the days"]),

    song("bedtime", "Goodnight Roco", GENTLE,
         "A soft dino lullaby as little Roco gets sleepy.",
         "[Intro]\nThe moon is up, the day is done,\nSleepy time for everyone.\n\n"
         "[Chorus]\nGoodnight, goodnight, little Roco,\nSoft and low, the stars will glow.\nTiny rawr... so soft and deep,\nTime for little dinos to sleep.\n\n"
         "[Verse 1]\nThe sleepy clouds drift slow and low,\nThe gentle breeze begins to blow,\nRoco yawns and rubs his eyes,\nUnderneath the starry skies.\n\n"
         "[Chorus]\nGoodnight, goodnight, little Roco,\nSoft and low, the stars will glow.\nTiny rawr... so soft and deep,\nTime for little dinos to sleep.\n\n"
         "[Verse 2]\nSnuggle down and hold him tight,\nRoco whispers soft goodnight,\nClose your eyes, the day is through,\nRoco's dreaming here with you.\n\n"
         "[Outro]\nSweet dreams, sweet dreams, off we go,\nRoco loves you... soft and slow.",
         [sc("The moon is up, the day is done.", "yawning softly under a big smiling moon", ["moon", "night"]),
          sc("Goodnight, goodnight, little Roco.", "floating gently among soft twinkling stars", ["stars", "night"]),
          sc("Tiny rawr... so soft and deep.", "doing a tiny sleepy yawn-roar", ["sleepy", "roar"]),
          sc("Time for little dinos to sleep.", "snuggling into a cozy nest bed", ["nest", "sleep"]),
          sc("The sleepy clouds drift slow and low.", "watching slow sleepy clouds drift by", ["clouds", "sleepy"]),
          sc("Roco yawns and rubs his eyes.", "yawning and rubbing its eyes", ["yawn", "night"]),
          sc("Snuggle down and hold him tight.", "hugging a tiny soft blanket", ["blanket", "cozy"]),
          sc("Roco loves you... soft and slow.", "closing its eyes with a gentle content smile", ["sleep", "dream"])],
         "GOODNIGHT ROCO", "sleepy and cozy under a soft crescent moon with a blanket",
         ["bedtime song", "lullaby", "sleep music for kids", "dino lullaby"]),

    song("manners", "Roco Says Please", DANCE,
         "Roco learns please, thank you and sharing - with a gentle rawr.",
         "[Intro]\nKind and gentle, that's the way,\nRoco's got nice words to say!\n\n"
         "[Chorus]\nPlease and thank you, kind and true,\nThat's what Roco likes to do!\nShare a smile and a gentle rawr,\nBeing kind is who we are!\n\n"
         "[Verse 1]\nIf you'd like a turn to play,\nSay 'please' in the kindest way,\nWhen a friend has helped you out,\n'Thank you' is what it's about!\n\n"
         "[Chorus]\nPlease and thank you, kind and true,\nThat's what Roco likes to do!\nShare a smile and a gentle rawr,\nBeing kind is who we are!\n\n"
         "[Verse 2]\nRoco shares and Roco cares,\nHelping friends with gentle rawrs,\nHold the door and wait your turn,\nBeing kind is what we learn!\n\n"
         "[Outro]\nPlease and thank you, me and you,\nRoco's proud of all you do!",
         [sc("Kind and gentle, that's the way!", "smiling kindly with a little friend", ["kind", "friends"]),
          sc("Please and thank you, kind and true!", "saying please with a polite little nod", ["please", "polite"]),
          sc("Share a smile and a gentle rawr!", "smiling warmly with a soft gentle roar", ["smile", "roar"]),
          sc("If you'd like a turn to play!", "kindly sharing a toy with a friend", ["share", "toy"]),
          sc("'Thank you' is what it's about!", "saying thank you and giving a hug", ["thankyou", "hug"]),
          sc("Roco shares and Roco cares!", "helping a friend carry a basket", ["help", "share"]),
          sc("Hold the door and wait your turn!", "politely holding a door open", ["door", "kind"]),
          sc("Roco's proud of all you do!", "waving warmly with happy friends", ["friends", "wave"])],
         "ROCO SAYS PLEASE", "sharing kindly and smiling with little dino friends",
         ["manners song", "please and thank you", "kindness for kids"]),

    song("wash", "Wash Your Claws, Roco!", DANCE,
         "A fun song about washing your hands - dino claws and soapy bubbles!",
         "[Intro]\nLittle claws get dirty too,\nHere's the thing that we should do!\n\n"
         "[Chorus]\nScrub-a-dub, wash your claws,\nSoapy bubbles, dino paws!\nRub and rinse them, nice and clean,\nCleanest dino ever seen - rawr!\n\n"
         "[Verse 1]\nWater on and soap up high,\nBubbles floating to the sky!\nIn between and all around,\nScrub until they're squeaky-sound!\n\n"
         "[Chorus]\nScrub-a-dub, wash your claws,\nSoapy bubbles, dino paws!\nRub and rinse them, nice and clean,\nCleanest dino ever seen - rawr!\n\n"
         "[Verse 2]\nRoco, Roco, rawr-rawr-RAWR,\nCleanest claws in dino-land by far!\nDry them off and give a cheer,\nHealthy Roco, year to year!\n\n"
         "[Outro]\nClean and happy, off we go,\nWash with Roco - now you know!",
         [sc("Little claws get dirty too!", "looking at its little claws by a sink", ["claws", "sink"]),
          sc("Scrub-a-dub, wash your claws!", "scrubbing with lots of soapy bubbles", ["soap", "bubbles"]),
          sc("Soapy bubbles, dino paws!", "giggling among floating soap bubbles", ["bubbles", "wash"]),
          sc("Water on and soap up high!", "turning on the tap with a splash", ["water", "tap"]),
          sc("Bubbles floating to the sky!", "watching bubbles float up high", ["bubbles", "sky"]),
          sc("Rub and rinse them, nice and clean!", "rinsing clean claws under the water", ["rinse", "clean"]),
          sc("Cleanest dino ever seen - rawr!", "showing sparkly clean claws with a happy roar", ["clean", "roar"]),
          sc("Wash with Roco - now you know!", "drying claws with a fluffy towel, waving", ["towel", "wave"])],
         "WASH YOUR CLAWS!", "scrubbing happily with soapy bubbles at a sink",
         ["wash your hands song", "healthy habits", "good habits for kids"]),

    song("weather", "Roco and the Weather", DANCE,
         "Roco stomps and roars through sunny, rainy and windy weather.",
         "[Intro]\nLook outside with Roco, see,\nWhat's the weather going to be?\n\n"
         "[Chorus]\nSunny, rainy, windy day,\nStomp with Roco - rawr, hooray!\nWhat's the weather? Look and see,\nRoar the weather with Roco and me!\n\n"
         "[Verse 1]\nSun is warm and bright and round,\nRain goes pitter-patter down,\nWind will whoosh and swirl the leaves,\nThen a rainbow through the trees!\n\n"
         "[Chorus]\nSunny, rainy, windy day,\nStomp with Roco - rawr, hooray!\nWhat's the weather? Look and see,\nRoar the weather with Roco and me!\n\n"
         "[Verse 2]\nStomp in puddles, splash-splash-splash,\nRoco loves a rainy dash!\nRoco, Roco, rawr-rawr-RAWR -\nEvery sky a superstar!\n\n"
         "[Outro]\nEvery day a brand new sky,\nRoar the weather, wave bye-bye!",
         [sc("Look outside with Roco, see!", "peeking out a round window at the sky", ["window", "weather"]),
          sc("Sun is warm and bright and round!", "basking under a warm bright sun", ["sun", "warm"]),
          sc("Rain goes pitter-patter down!", "splashing in puddles under raindrops", ["rain", "puddle"]),
          sc("Wind will whoosh and swirl the leaves!", "spinning as the wind swirls leaves", ["wind", "leaves"]),
          sc("Then a rainbow through the trees!", "smiling at a rainbow over the trees", ["rainbow", "trees"]),
          sc("Stomp with Roco - rawr, hooray!", "stomping happily with a little umbrella", ["umbrella", "stomp"]),
          sc("Stomp in puddles, splash-splash-splash!", "splashing big in a puddle", ["puddle", "splash"]),
          sc("Roar the weather, wave bye-bye!", "waving under a bright sky with a rainbow", ["rainbow", "wave"])],
         "ROCO & THE WEATHER", "under a sun, a cloud and a rainbow with a little umbrella",
         ["weather song", "sunny rainy windy", "weather for kids"]),
]


def lock_roco():
    init_db()
    with session_scope() as s:
        ch = s.exec(select(Channel).where(Channel.name == "Little Stars")).first()
        if ch is None:
            ch = Channel(name="Little Stars", niche="Kids Songs & Nursery Rhymes", kind="kids_song",
                         default_voice="en-US-AnaNeural", status=ChannelStatus.EXPERIMENTAL,
                         settings={})
            s.add(ch)
            s.flush()
            s.refresh(ch)
        d = dict(ch.settings or {})
        d["characters"] = ROCO
        d["mascot_name"] = "Roco"
        d["kids_style"] = "upbeat_pop"
        d["kids_scenes"] = 8
        hero = ROOT / "data" / "_char_dino.png"
        ref = ASSETS_DIR / f"channel_{ch.id}_cast.png"
        if hero.exists():
            try:
                shutil.copyfile(hero, ref)
                d["character_ref"] = str(ref)
            except Exception:
                pass
        ch.settings = d
        ch.visual_style = ("bright soft 3D Pixar-style cartoon, rounded shapes, teal-green and sunny-yellow "
                           "with navy starry accents, thick clean edges, cozy, wholesome")
        ch.description = ("Roco the Dino - super-catchy sing-and-stomp songs and animation for toddlers, "
                          "starring one lovable baby dinosaur.")
        s.add(ch)
        # clear the previous idea-stage songs (the Lumi catalog) so we reseed cleanly
        removed = 0
        for v in s.exec(select(Video).where(Video.channel_id == ch.id,
                                            Video.status == VideoStatus.IDEA)).all():
            try:
                s.delete(v)
                removed += 1
            except Exception:
                pass
        return ch.id, removed


def seed(channel_id):
    created = []
    with session_scope() as s:
        for sg in SONGS:
            plan, slug = sg["plan"], sg["slug"]
            v = Video(channel_id=channel_id, topic=plan["title"], title=plan["title"], fmt="long",
                      status=VideoStatus.IDEA,
                      meta={"song_plan": plan, "slug": slug, "flagship": slug == "flagship", "publish": False})
            s.add(v)
            s.flush()
            s.refresh(v)
            created.append((slug, v.id, plan["title"]))
    return created


def main():
    cid, removed = lock_roco()
    ids = seed(cid)
    print(f"Little Stars channel id={cid} | Roco LOCKED (cast + reference image) | cleared {removed} old songs")
    print(f"seeded {len(ids)} engineered Roco songs:")
    for slug, vid, title in ids:
        flag = " (FLAGSHIP)" if slug == "flagship" else ""
        print(f"  • [{vid}] {title}{flag}")


if __name__ == "__main__":
    main()
