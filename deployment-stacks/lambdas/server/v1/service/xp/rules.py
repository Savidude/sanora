"""How much XP a learner's message earns. Plain calculation, no AWS calls."""

import re
import unicodedata
from typing import Any

XP_PER_WORD = 2
# Longer messages earn no more, so that padding a message does not pay.
MAX_WORDS = 12
# The share of the XP kept for each severity, from 0 (correct) to 5 (meaning lost).
ACCURACY_PERCENT = {0: 100, 1: 90, 2: 75, 3: 50, 4: 25, 5: 0}
# Used when a mistake could not be scored, so that our failure costs the learner little.
UNSCORED_MISTAKE_SEVERITY = 1

# Letters, with hyphens and apostrophes inside a word ("linja-auto", "vaa'an").
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")


def words(message: str) -> list[str]:
    """Return the message's words in order, ignoring case and punctuation."""
    return _WORD.findall(unicodedata.normalize("NFC", message).lower())


def word_count(message: str) -> int:
    """Return how many different words count towards the message's XP."""
    return min(len(set(words(message))), MAX_WORDS)


def normalize_message(message: str) -> str:
    """Return the form in which two messages count as the same message."""
    return " ".join(words(message))


def effective_severity(
    message_score: dict[str, Any] | None, review: dict[str, Any] | None
) -> int:
    """Return the message's severity, judged from the review if it was not scored."""
    severity = (message_score or {}).get("severity")
    if severity is not None:
        return int(severity)
    has_mistake = bool((review or {}).get("error_details"))
    return UNSCORED_MISTAKE_SEVERITY if has_mistake else 0


def is_unrelated(message_score: dict[str, Any] | None) -> bool:
    """Return whether the message was judged to have nothing to do with the story."""
    return (message_score or {}).get("is_related") is False


def message_xp(message: str, severity: int) -> int:
    """Return the XP for a related message, with halves rounded up."""
    full_xp = XP_PER_WORD * word_count(message)
    return (full_xp * ACCURACY_PERCENT[severity] + 50) // 100
