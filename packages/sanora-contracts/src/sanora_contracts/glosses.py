"""The English hints older tutor messages carry inside their Finnish.

The tutor now writes plain Finnish and sends its English help separately, as
`TutorResponse.annotations`. Messages written before that follow each Finnish
word with its English in `[[ ]]` and harder words also with a short
translation in parentheses: `istuutuu[[sits down]](sits down) ja[[and]]`. Such
messages stay in the conversation history, so readers that need only the
Finnish (the reviewer, the narration voice) still strip both.
"""

import re

_WORD_GLOSS = re.compile(r"\[\[.*?\]\]")
_PHRASE_GLOSS = re.compile(r"\s*\([^)]*\)")
_SPACES = re.compile(r"\s+")


def strip_glosses(text: str) -> str:
    """Return the Finnish of a tutor message without `[[gloss]]` and `(help)`.

    A parenthesis that comes after the punctuation, as in `tiukasti. (firmly)`,
    is removed as well, and runs of whitespace become one space.
    """
    without_glosses = _PHRASE_GLOSS.sub("", _WORD_GLOSS.sub("", text))
    return _SPACES.sub(" ", without_glosses).strip()
