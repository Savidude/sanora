"""The performance script: who reads each line of a scene, and in what mood."""

from __future__ import annotations

import logging
import re
from typing import Any

from google.genai import types

from models.narration import NARRATOR, CastMember, Script, ScriptLine

logger = logging.getLogger(__name__)

SCRIPT_MODEL = "gemini-3.8-flash"
NARRATOR_MOOD = "calm and clear storyteller"

PROMPT = """\
You prepare a Finnish story scene to be read aloud by voice actors.

Split the Finnish text into consecutive lines and say who reads each line:
- "Narrator" reads everything outside quotation marks, including dialogue tags
  such as "hän huutaa" and the closing question to "you".
- Quoted speech is read by the character who says it. Name the character the
  way the story does, in Finnish (for example "Vartija", "Liisa", "Tyttö").
  A written note or sign that is read out is read by the Narrator.
- "You" (sinä) is the listener and never speaks a line.
{known_cast}
Copy the Finnish text exactly: every word and punctuation mark, in order,
nothing added, changed or left out. Quotation marks may go with either line.

For each line give a mood: 2-5 English words describing how it should sound
in this moment (for example "calm, relieved" or "angry, shouting").

List every character who speaks, with gender and age as the story suggests.
Do not list the Narrator.

The English version below is only there to help you understand the scene.

<finnish>
{finnish}
</finnish>

<english>
{english}
</english>
"""

KNOWN_CAST = """
These characters have spoken earlier in the story. If one of them speaks
again, use exactly the same name: {names}.
"""


def narrator_only(finnish: str) -> Script:
    """A script in which the Narrator reads the whole scene."""
    return Script(
        characters=[],
        lines=[ScriptLine(speaker=NARRATOR, text=finnish, mood=NARRATOR_MOOD)],
    )


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def build_prompt(finnish: str, english: str, known_cast: list[CastMember]) -> str:
    """Render the prompt, naming the characters who already have a voice."""
    known = (
        KNOWN_CAST.format(names=", ".join(f'"{member.name}"' for member in known_cast))
        if known_cast
        else ""
    )
    values = {"finnish": finnish, "english": english, "known_cast": known}
    # One pass, so braces inside the story text are never expanded.
    return re.sub(
        r"\{(finnish|english|known_cast)\}",
        lambda match: values[match.group(1)],
        PROMPT,
    )


def make_script(
    client: Any,
    finnish: str,
    english: str,
    known_cast: list[CastMember],
) -> tuple[Script, bool]:
    """Return the performance script, and whether it came from the model.

    The script must contain the Finnish exactly as written. If the model
    changed it, or the request failed, the Narrator reads the whole scene:
    the audio is plainer but still says what the learner sees.
    """
    try:
        response = client.models.generate_content(
            model=SCRIPT_MODEL,
            contents=build_prompt(finnish, english, known_cast),
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=Script,
                temperature=0,
            ),
        )
        script = response.parsed
        if not isinstance(script, Script):
            script = Script.model_validate_json(response.text or "")
    except Exception:
        logger.exception("The performance script request failed")
        return narrator_only(finnish), False

    lines = [line for line in script.lines if line.text.strip()]
    if not lines or _compact("".join(line.text for line in lines)) != _compact(finnish):
        logger.warning("The performance script changed the text; using the narrator")
        return narrator_only(finnish), False

    lines = [
        line.model_copy(
            update={
                "text": line.text.strip(),
                "mood": line.mood.strip() or NARRATOR_MOOD,
            }
        )
        for line in lines
    ]
    return Script(characters=script.characters, lines=lines), True
