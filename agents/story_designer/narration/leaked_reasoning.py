"""Catch the narrator's planning text before it reaches the story.

gpt-oss-20b sometimes wrote its reasoning into the answer instead of the reasoning block, for
example "We need to produce 3 turns. ... Let's write.You accept the loan." or a long loop of
"Must not add new problem." before the real line. Those words would be shown to learners as
part of the story. gpt-oss-120b, the narrator now, has not leaked in evaluations so far, but
no one reads a story before learners do, so this stays as a cheap safety net.

The narrator always talks to the user as "you" and never talks about the story itself, so
lines that mention the user, turns, nudges, grammar or story directions, or that start like a
plan ("We need to ...", "Must ..."), are reasoning. Leaked answers are retried; if every
attempt leaks, the planning sentences are cut off and the story sentences after them kept.
"""

import re
from collections import Counter

from common.logger import get_logger

from ..models.curriculum import Curriculum
from ..util import extract_text

logger = get_logger(__name__)

# Attempts before falling back to cutting the leaked sentences out of the last answer.
MAX_ATTEMPTS = 3

# Concept codes the narrator is shown, such as direction_of_movement. Only codes with an
# underscore: the others ("time", "colours", "furniture") are ordinary story words.
_CONCEPT_CODES = sorted(
    {
        item.code
        for level in Curriculum.load().levels
        for item in [*level.grammar_concepts, *level.word_categories]
        if "_" in item.code
    },
    key=len,
    reverse=True,
)

# Words about writing the story rather than the story itself. Checked per sentence.
_META_PATTERNS = [
    # "the user's action", but not "another user" in a story about an office.
    r"\bthe user'?s?\b",
    r"\bassistant turns?\b",
    r"\bnudges?\b",
    r"\bstory direction\b",
    r"\bgrammar\b",
    r"\b(?:past|present|future|perfect|continuous) tense\b",
    r"\bcomplications?\b",
    r"\b(?:this|next|final|first|second|third|each|every) turn\b",
    r"\bturns?\s*\d",
    r"\b\d+ (?:more )?turns\b",
    r"\bthe (?:narrator|protagonist)\b",
    r"\bsentences\b",
    r"\blet'?s (?:write|produce|craft|respond|answer|output|draft|do it|do that|incorporate)\b",
    r"\bincorporate\b",
    r"\b(?:" + "|".join(map(re.escape, _CONCEPT_CODES)) + r")\b",
]
# Sentences that read like a plan, e.g. "We need to produce..." or "Must keep...". Checked
# with dialogue removed, so a character saying "We must hurry" is not matched.
_PLAN_START = (
    r"^(?:(?:we|i) (?:need to|must|should|have to|will now)|must|ensure|need to|should(?! you\b)|"
    r"provide|end with|end\.?$|that ends\.?$)"
)
_LEAK = re.compile("|".join(_META_PATTERNS), re.IGNORECASE)
_PLAN = re.compile(_PLAN_START, re.IGNORECASE)

# Quoted dialogue is kept whole while splitting, so a line like
# He says, "I need to go. Now." stays one sentence that starts with "He".
_QUOTE = re.compile(r"“[^”]*”?|\"[^\"]*\"?")
_PLACEHOLDER = "\x00{}\x00"
_PLACEHOLDER_RE = re.compile("\x00(\\d+)\x00")

# Split after sentence-ending punctuation, even when the model glued the next sentence on
# without a space ("Let's write.You accept ...").
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?…\x00])\s*(?=[A-Z\x00])|\n+")

# A sentence repeated this often is a generation loop, not storytelling.
_REPEAT_LIMIT = 3


def _sentences(text: str) -> list[str]:
    quotes: list[str] = []

    def protect(match: re.Match) -> str:
        quotes.append(match.group(0))
        return _PLACEHOLDER.format(len(quotes) - 1)

    protected = _QUOTE.sub(protect, text)
    return [
        _PLACEHOLDER_RE.sub(lambda m: quotes[int(m.group(1))], s).strip()
        for s in _SENTENCE_SPLIT.split(protected)
        if s.strip()
    ]


def _is_leaked_sentence(sentence: str) -> bool:
    narration = _QUOTE.sub("", sentence).strip()
    return bool(_LEAK.search(sentence) or _PLAN.search(narration))


def _has_repetition_loop(sentences: list[str]) -> bool:
    counts = Counter(s.lower() for s in sentences if len(s.split()) >= 3)
    return any(n >= _REPEAT_LIMIT for n in counts.values())


def looks_like_leaked_reasoning(text: str) -> bool:
    """Return True if *text* contains planning text instead of only story text."""
    sentences = _sentences(text)
    return _has_repetition_loop(sentences) or any(
        _is_leaked_sentence(s) for s in sentences
    )


def strip_leaked_reasoning(text: str) -> str:
    """Keep only the story sentences after the last leaked sentence.

    Reasoning comes before the story line, so everything up to and including the last leaked
    sentence is dropped. Returns "" when nothing clean is left.
    """
    sentences = _sentences(text)
    last_leak = max(
        (i for i, s in enumerate(sentences) if _is_leaked_sentence(s)), default=-1
    )
    kept = sentences[last_leak + 1 :]
    # Drop any remaining repeats of a looping sentence.
    counts = Counter(s.lower() for s in kept)
    kept = [s for s in kept if counts[s.lower()] < _REPEAT_LIMIT]
    return " ".join(kept)


def invoke_narrator(llm, messages: list, purpose: str) -> str:
    """Invoke the narrator and return clean story text, or "" if it produced none.

    Empty answers and answers with leaked reasoning are retried. If every attempt leaks, the
    planning sentences are cut out of each answer and the longest clean remainder is used.
    """
    cleaned_attempts: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = llm.invoke(messages)
        text = extract_text(response.content).strip()
        if not text:
            logger.warning(
                "Narrator returned an empty response",
                extra={
                    "purpose": purpose,
                    "attempt": attempt,
                    "stop_reason": response.response_metadata.get("stopReason"),
                },
            )
            continue
        if not looks_like_leaked_reasoning(text):
            return text
        logger.warning(
            "Narrator leaked its reasoning into the story",
            extra={"purpose": purpose, "attempt": attempt, "text": text[:500]},
        )
        cleaned_attempts.append(strip_leaked_reasoning(text))

    cleaned = max(cleaned_attempts, key=len, default="")
    if cleaned_attempts:
        logger.error(
            "Narrator leaked reasoning on every attempt; using the cleaned text",
            extra={"purpose": purpose, "cleaned": cleaned},
        )
    return cleaned
