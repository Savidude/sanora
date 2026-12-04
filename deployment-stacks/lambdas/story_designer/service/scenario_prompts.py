"""Prompt and ingredient pools for generating story openings.

LLMs collapse onto the same "most likely" opening when the prompt never
changes, so the variety comes from ingredients sampled in code.
"""

GENRES = (
    "cozy mystery", "comedy", "science fiction", "adventure", "slice of life",
    "gentle ghost story", "romance", "fairy tale", "sports drama",
    "heist", "survival", "historical", "workplace comedy", "detective story",
    "magical realism", "travel story", "family drama", "superhero parody",
)
SETTINGS = (
    "a night bus in a big city", "a fish market at dawn", "a lighthouse",
    "the kitchen of a space station", "a crowded wedding", "a lakeside sauna",
    "a hospital during the night shift", "a gas station in the desert",
    "a school talent show", "a ferry in a storm", "a bakery at 4 a.m.",
    "a museum after closing time", "a mountain hut in the snow",
    "a busy airport gate", "a small-town radio station", "a rooftop garden",
    "a train stuck in a tunnel", "a football stadium", "a laundromat",
    "an island with one shop", "a moving elevator", "a camping trip in the rain",
    "a job interview", "a supermarket on its last day open", "a zoo at feeding time",
    "a village festival", "a submarine", "a hair salon", "a frozen lake",
)
PROTAGONISTS = (
    "an old fisherman", "a nine-year-old girl", "a nervous taxi driver",
    "a retired astronaut", "a street musician", "a professional dog walker",
    "a new nurse", "a tired chef", "a grandmother learning to skateboard",
    "a delivery rider", "a teenage chess champion", "a shy librarian",
    "a farmer with too many goats", "a famous actor in disguise",
    "a robot that cleans windows", "one of twin brothers", "a wedding photographer",
    "a bus driver on their last day", "an exchange student", "a park ranger",
    "a mail carrier", "a talking cat", "a nervous magician", "a ship's cook",
)
HOOKS = (
    "a stranger already knows their name",
    "all the lights in town go out",
    "they receive a package meant for someone else",
    "an animal will not stop following them",
    "they get a message dated next week",
    "they win a prize for a contest they never entered",
    "everyone around them suddenly stops talking",
    "they overhear a secret they should not know",
    "a small mistake makes them famous overnight",
    "something they lost years ago comes back",
    "something important disappears in front of everyone",
    "they hear a strange sound that nobody else hears",
    "their best friend lies to them for the first time",
    "the weather does something impossible",
    "they must finish an important task before sunset",
    "a famous person asks them for help",
    "they accidentally swap bags with someone",
    "a map they drew as a child turns out to be real",
)
OPENING_STYLES = (
    "Start with a line of dialogue.",
    "Start in the middle of the action.",
    "Start with a surprising fact about the character.",
    "Start with a sound or a smell.",
    "Start with a time and a place.",
)

# The reader plays the main character, and the story is told to them as "you". Openings are
# written the same way, so it is never unclear which character the reader is: with a
# third-person opening like "Mia's partner has not arrived", the story agents sometimes
# mistook the reader for the partner.
SYSTEM_PROMPT = (
    "You write story openings for language learners. Reply with ONLY the "
    "opening scene: at most 2 short sentences and under 40 words in total, "
    "in simple English (everyday words, no long clauses), that makes the "
    "reader curious about what happens next. No title, no quotes, no preamble.\n"
    "The reader is the main character. Write in the second person: always call "
    "the main character \"you\" and \"your\", never by a name, \"he\" or \"she\". "
    "Other characters may have names. Do not start with \"You are\": show who "
    "you are through what you do or where you are.\n"
    "Make it clear what you want or have to do, so the story has a goal.\n"
    "The ingredients are suggestions. If one does not fit naturally with the others, "
    "change it so the scene makes sense. Small, playful touches of fantasy are fine; "
    "keep the scene easy to picture."
)
USER_PROMPT = (
    "Write the opening scene of a new story using these ingredients:\n"
    "- Genre: {genre}\n"
    "- Setting: {setting}\n"
    "- Main character (the reader, written as \"you\"): {protagonist}\n"
    "- Inciting event: {hook}\n"
    "- Style: {style}\n"
    "{recent}"
)
RECENT_SCENARIOS_PROMPT = (
    "\nThese openings were already used. Do not reuse their ideas, "
    "objects or sentence patterns:\n{listed}\n"
)
