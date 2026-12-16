"""Phase 0 of scene narration: a listening test for Gemini Flash TTS in Finnish.

For each sample scene in scenes.py this script:

1. strips the glosses from the tutor message (clean Finnish),
2. asks Gemini Flash for a performance script: who says each line, in what mood,
3. picks a voice for each character from a small pool,
4. synthesizes several variants: the whole scene with each candidate narrator
   voice, and the full cast with moods on the Flash and Flash Lite TTS models,
5. transcribes every clip back with Gemini to catch skipped words, instructions
   read aloud or English slipping in,
6. writes out/<scene>/<variant>.wav, out/results.json and out/index.html, a
   listening page with ratings that a native speaker can fill in.

Run from the repository root:

    uv run --with "google-genai>=3.9" python examples/narration_spike/spike.py

GEMINI_API_KEY is read from the environment, or else from agents/.env.
"""

from __future__ import annotations

import argparse
import difflib
import html
import io
import json
import os
import re
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from google import genai
from google.genai import errors
from google.genai import types as T
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent))
from scenes import SCENES

HERE = Path(__file__).parent
REPO_ROOT = HERE.parents[1]

TEXT_MODEL = "gemini-3.8-flash"
TTS_MODEL = "gemini-3.8-flash-tts"
TTS_LITE_MODEL = "gemini-3.8-flash-lite-tts"

# Price per million audio output tokens, used only for a rough estimate. This is
# the published Gemini 2.5 Flash TTS price: check the 3.8 price before relying on it.
ASSUMED_USD_PER_M_AUDIO_TOKENS = 10.0

NARRATOR_CANDIDATES = ["Charon", "Kore", "Sulafat", "Iapetus"]
NARRATOR_STYLE = "calm and clear storyteller"
# Added to every line so the pace suits an A1 learner.
PACE = "speak clearly, a little slower than normal conversation"

# Gemini's prebuilt voices, grouped by how they tend to sound.
VOICE_POOL: dict[tuple[str, str], list[str]] = {
    ("female", "young"): ["Leda", "Laomedeia", "Aoede"],
    ("female", "adult"): ["Despina", "Erinome", "Callirrhoe"],
    ("female", "old"): ["Gacrux", "Vindemiatrix"],
    ("male", "young"): ["Puck", "Fenrir", "Zubenelgenubi"],
    ("male", "adult"): ["Orus", "Alnilam", "Achird"],
    ("male", "old"): ["Algenib", "Sadaltager"],
}

NARRATOR = "Narrator"

# --- 1. Clean text -----------------------------------------------------------

_WORD_GLOSS = re.compile(r"\[\[.*?\]\]")
_PHRASE_GLOSS = re.compile(r"\s*\([^)]*\)")


def clean_text(message: str) -> str:
    """Remove `[[gloss]]` and `(help)` from a tutor message, the tutor's own way."""
    text = _PHRASE_GLOSS.sub("", _WORD_GLOSS.sub("", message))
    return re.sub(r"\s+", " ", text).strip()


# --- 2. Performance script ---------------------------------------------------


class Character(BaseModel):
    name: str
    gender: Literal["female", "male", "unknown"]
    age: Literal["child", "young", "adult", "old"]


class ScriptLine(BaseModel):
    speaker: str
    text: str
    mood: str


class Script(BaseModel):
    characters: list[Character]
    lines: list[ScriptLine]


SCRIPT_PROMPT = """\
You prepare a Finnish story scene to be read aloud by voice actors.

Split the Finnish text into consecutive lines and say who reads each line:
- "Narrator" reads everything outside quotation marks, including dialogue tags
  such as "hän huutaa" and the closing question to "you".
- Quoted speech is read by the character who says it. Name the character the
  way the story does, in Finnish (for example "Vartija", "Liisa", "Tyttö").
  A written note or sign that is read out is read by the Narrator.
- "You" (sinä) is the listener and never speaks a line.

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


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def make_script(
    client: genai.Client, finnish: str, english: str
) -> tuple[Script, bool]:
    """Return the performance script, and whether it passed the exact-text check.

    If the model changed the text, fall back to the Narrator reading it all.
    """
    response = client.models.generate_content(
        model=TEXT_MODEL,
        contents=SCRIPT_PROMPT.format(finnish=finnish, english=english),
        config=T.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=Script,
            temperature=0,
        ),
    )
    script: Script = response.parsed
    if _compact("".join(line.text for line in script.lines)) == _compact(finnish):
        return script, True
    fallback = Script(
        characters=[],
        lines=[ScriptLine(speaker=NARRATOR, text=finnish, mood=NARRATOR_STYLE)],
    )
    return fallback, False


# --- 3. Voices ---------------------------------------------------------------


def cast_voices(characters: list[Character], narrator_voice: str) -> dict[str, str]:
    """Give each character the first free voice that fits their gender and age."""
    voices = {NARRATOR: narrator_voice}
    used = {narrator_voice}
    for character in characters:
        gender = character.gender if character.gender != "unknown" else "female"
        age = "young" if character.age == "child" else character.age
        pool = VOICE_POOL[(gender, age)] + [v for vs in VOICE_POOL.values() for v in vs]
        voices[character.name] = next(v for v in pool if v not in used)
        used.add(voices[character.name])
    return voices


# --- 4. Synthesis ------------------------------------------------------------


@dataclass
class Clip:
    wav: bytes
    seconds: float
    audio_tokens: int
    latency: float


def _voice(name: str) -> T.VoiceConfig:
    return T.VoiceConfig(prebuilt_voice_config=T.PrebuiltVoiceConfig(voice_name=name))


def _to_wav(data: bytes, mime_type: str) -> bytes:
    """The API returns WAV, or raw 24 kHz 16-bit PCM on some models: wrap that."""
    if "wav" in mime_type:
        return data
    rate = (
        int(re.search(r"rate=(\d+)", mime_type).group(1))
        if "rate=" in mime_type
        else 24000
    )
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(data)
    return buffer.getvalue()


def synthesize(
    client: genai.Client, model: str, lines: list[ScriptLine], voices: dict[str, str]
) -> Clip:
    """Synthesize the lines in one request, with each line's speaker and mood."""
    speakers = list(dict.fromkeys(line.speaker for line in lines))
    single = len(speakers) == 1
    parts = [
        T.Part(
            text=line.text,
            speech_metadata=T.SpeechMetadata(
                speaker=None if single else line.speaker,
                style=f"{line.mood}; {PACE}",
            ),
        )
        for line in lines
    ]
    if single:
        speech = T.SpeechConfig(
            language_code="fi-FI", voice_config=_voice(voices[speakers[0]])
        )
    else:
        speech = T.SpeechConfig(
            language_code="fi-FI",
            multi_speaker_voice_config=T.MultiSpeakerVoiceConfig(
                speaker_voice_configs=[
                    T.SpeakerVoiceConfig(speaker=s, voice_config=_voice(voices[s]))
                    for s in speakers
                ]
            ),
        )
    started = time.monotonic()
    response = _with_retry(
        lambda: client.models.generate_content(
            model=model,
            contents=[T.Content(role="user", parts=parts)],
            config=T.GenerateContentConfig(
                response_modalities=["AUDIO"], speech_config=speech
            ),
        )
    )
    latency = time.monotonic() - started
    blob = response.candidates[0].content.parts[0].inline_data
    wav = _to_wav(blob.data, blob.mime_type)
    with wave.open(io.BytesIO(wav)) as audio:
        seconds = audio.getnframes() / audio.getframerate()
    return Clip(
        wav, seconds, response.usage_metadata.candidates_token_count or 0, latency
    )


def _with_retry(call, attempts: int = 4):
    for attempt in range(attempts):
        try:
            return call()
        except errors.APIError as error:
            if error.code not in (429, 500, 503) or attempt == attempts - 1:
                raise
            time.sleep(2 * 2**attempt)
    raise AssertionError("unreachable")


# --- 5. Round-trip check -----------------------------------------------------


def _words(text: str) -> list[str]:
    return re.findall(r"[\wåäö-]+", text.lower())


def transcribe(client: genai.Client, wav: bytes, tries: int = 3) -> str:
    response = _with_retry(
        lambda: client.models.generate_content(
            model=TEXT_MODEL,
            contents=[
                T.Part.from_bytes(data=wav, mime_type="audio/wav"),
                (
                    "Transcribe this Finnish audio exactly as spoken. If any words are not "
                    "Finnish, write them as heard. Output only the transcript."
                ),
            ],
            config=T.GenerateContentConfig(temperature=0),
        )
    )
    # The model sometimes returns no text at all; try again before giving up.
    if response.text is None:
        if tries > 1:
            return transcribe(client, wav, tries - 1)
        reason = (
            response.candidates[0].finish_reason
            if response.candidates
            else "no candidates"
        )
        raise RuntimeError(f"the check returned no transcript ({reason})")
    return response.text.strip()


def match_score(expected: str, heard: str) -> float:
    return difflib.SequenceMatcher(a=_words(expected), b=_words(heard)).ratio()


# --- Running the test --------------------------------------------------------


@dataclass
class Variant:
    name: str
    description: str
    model: str
    voices: dict[str, str]
    file: str = ""
    seconds: float = 0.0
    audio_tokens: int = 0
    latency: float = 0.0
    transcript: str = ""
    match: float = 0.0
    error: str = ""


@dataclass
class SceneResult:
    id: str
    about: str
    english: str
    finnish: str
    script_ok: bool
    script: list[dict] = field(default_factory=list)
    characters: list[dict] = field(default_factory=list)
    variants: list[Variant] = field(default_factory=list)


def run_variant(
    tts: genai.Client,
    text: genai.Client,
    out_dir: Path,
    variant: Variant,
    lines,
    check: bool,
) -> Variant:
    try:
        clip = synthesize(tts, variant.model, lines, variant.voices)
        path = out_dir / f"{variant.name}.wav"
        path.write_bytes(clip.wav)
        variant.file = str(path.relative_to(out_dir.parent))
        variant.seconds = round(clip.seconds, 1)
        variant.audio_tokens = clip.audio_tokens
        variant.latency = round(clip.latency, 1)
        if check:
            try:
                heard = transcribe(text, clip.wav)
                spoken = " ".join(line.text for line in lines)
                variant.match = round(match_score(spoken, heard), 3)
                variant.transcript = heard
            except Exception as error:  # noqa: BLE001  the clip is fine; only the check failed
                variant.transcript = f"({error})"
    except Exception as error:  # noqa: BLE001  one failed clip should not end the test
        variant.error = f"{type(error).__name__}: {error}"[:400]
    print(
        f"  {variant.name}: {variant.error or f'{variant.seconds}s, match {variant.match}'}"
    )
    return variant


def run_scene(
    tts, text, scene: dict, out_root: Path, check: bool, workers: int
) -> SceneResult:
    print(f"[{scene['id']}]")
    finnish = clean_text(scene["message"])
    script, script_ok = make_script(text, finnish, scene["message_en"])
    narrator_only = [ScriptLine(speaker=NARRATOR, text=finnish, mood=NARRATOR_STYLE)]
    cast = cast_voices(script.characters, NARRATOR_CANDIDATES[0])

    variants = [
        (
            Variant(
                name=f"narrator-{voice.lower()}",
                description=f"Narrator only: {voice}",
                model=TTS_MODEL,
                voices={NARRATOR: voice},
            ),
            narrator_only,
        )
        for voice in NARRATOR_CANDIDATES
    ] + [
        (
            Variant("cast-flash", "Full cast with moods (Flash TTS)", TTS_MODEL, cast),
            script.lines,
        ),
        (
            Variant(
                "cast-lite",
                "Full cast with moods (Flash Lite TTS)",
                TTS_LITE_MODEL,
                cast,
            ),
            script.lines,
        ),
    ]
    out_dir = out_root / scene["id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = list(
            pool.map(
                lambda pair: run_variant(tts, text, out_dir, pair[0], pair[1], check),
                variants,
            )
        )
    return SceneResult(
        id=scene["id"],
        about=scene["about"],
        english=scene["message_en"],
        finnish=finnish,
        script_ok=script_ok,
        script=[
            line.model_dump() | {"voice": cast.get(line.speaker, "")}
            for line in script.lines
        ],
        characters=[c.model_dump() for c in script.characters],
        variants=done,
    )


def _scene_from_dict(data: dict) -> SceneResult:
    return SceneResult(**{**data, "variants": [Variant(**v) for v in data["variants"]]})


def load_api_key() -> str:
    if key := os.getenv("GEMINI_API_KEY"):
        return key
    env_file = REPO_ROOT / "agents" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "GEMINI_API_KEY" and value.strip():
                return value.strip().strip("'\"")
    sys.exit("GEMINI_API_KEY is not set and was not found in agents/.env")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenes", nargs="*", help="scene ids to run (default: all)")
    parser.add_argument("--out", type=Path, default=HERE / "out")
    parser.add_argument(
        "--no-check", action="store_true", help="skip the round-trip check"
    )
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    key = load_api_key()
    text_client = genai.Client(api_key=key)
    # Per-line speaker and style (SpeechMetadata) is only accepted by v1alpha.
    tts_client = genai.Client(
        api_key=key, http_options=T.HttpOptions(api_version="v1alpha")
    )

    scenes = [s for s in SCENES if not args.scenes or s["id"] in args.scenes]
    results = [
        run_scene(tts_client, text_client, s, args.out, not args.no_check, args.workers)
        for s in scenes
    ]

    args.out.mkdir(parents=True, exist_ok=True)
    results_file = args.out / "results.json"
    # Keep earlier results for scenes that were not rerun this time.
    if args.scenes and results_file.exists():
        new_ids = {r.id for r in results}
        earlier = [
            _scene_from_dict(d)
            for d in json.loads(results_file.read_text())
            if d["id"] not in new_ids
        ]
        order = [s["id"] for s in SCENES]
        results = sorted(earlier + results, key=lambda r: order.index(r.id))
    results_file.write_text(
        json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2)
    )
    (args.out / "index.html").write_text(render_page(results), encoding="utf-8")
    print_summary(results)
    print(f"\nOpen {args.out / 'index.html'}")


def print_summary(results: list[SceneResult]) -> None:
    clips = [v for r in results for v in r.variants if not v.error]
    if not clips:
        return
    seconds = sum(v.seconds for v in clips)
    tokens = sum(v.audio_tokens for v in clips)
    print(
        f"\n{len(clips)} clips, {seconds:.0f}s of audio, {tokens} audio tokens "
        f"({tokens / seconds:.1f}/s), about ${tokens * ASSUMED_USD_PER_M_AUDIO_TOKENS / 1e6:.3f} "
        f"at the assumed ${ASSUMED_USD_PER_M_AUDIO_TOKENS}/M audio tokens"
    )
    cast = [v for v in clips if v.name == "cast-flash"]
    if cast:
        per_scene = sum(v.seconds for v in cast) / len(cast)
        rate = tokens / seconds * ASSUMED_USD_PER_M_AUDIO_TOKENS / 1e6
        print(
            f"Cast clips average {per_scene:.1f}s, about ${per_scene * rate:.4f} each; "
            f"a 18-turn story is about ${18 * per_scene * rate:.2f}"
        )
    low = [
        (r.id, v.name, v.match)
        for r in results
        for v in r.variants
        if v.match and v.match < 0.9
    ]
    for scene_id, name, score in low:
        print(f"Check by ear: {scene_id}/{name} matched only {score:.0%} of the words")


# --- Listening page ----------------------------------------------------------

PAGE_STYLE = """
body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1c2030;line-height:1.5}
h1{font-size:1.6rem}h2{margin-top:2.5rem;border-top:1px solid #dde;padding-top:1.5rem}
.fi{font-size:1.15rem}.en,.muted{color:#667}
table{border-collapse:collapse;width:100%;margin:.75rem 0}td,th{border-bottom:1px solid #eef;padding:.35rem .5rem;text-align:left;vertical-align:top}
.v{display:grid;grid-template-columns:14rem 1fr;gap:.25rem 1rem;padding:.75rem 0;border-bottom:1px solid #eef}
.v audio{width:100%}.low{color:#b45309;font-weight:600}.err{color:#b91c1c}
.rate label{margin-right:.6rem;white-space:nowrap}.rate input[type=text]{width:100%;margin-top:.3rem}
details{margin-top:.25rem}button{font:inherit;padding:.4rem .9rem}
"""

RATING_SCRIPT = """
const KEY='narration-spike-ratings';
const saved=JSON.parse(localStorage.getItem(KEY)||'{}');
document.querySelectorAll('[data-clip]').forEach(el=>{
  const id=el.dataset.clip, r=saved[id]||{};
  el.querySelectorAll('input').forEach(i=>{
    if(i.type==='radio'){i.checked=r[i.dataset.k]===i.value}else{i.value=r.note||''}
    i.addEventListener('input',()=>{
      const cur=saved[id]||(saved[id]={});
      if(i.type==='radio'){cur[i.dataset.k]=i.value}else{cur.note=i.value}
      localStorage.setItem(KEY,JSON.stringify(saved));
    });
  });
});
document.getElementById('copy').onclick=()=>{
  navigator.clipboard.writeText(JSON.stringify(saved,null,2));
  document.getElementById('copy').textContent='Copied';
};
"""


def _rating(clip_id: str) -> str:
    rows = []
    for key, label in (("accent", "Sounds native"), ("mood", "Fits the mood")):
        options = "".join(
            f'<label><input type="radio" name="{clip_id}-{key}" data-k="{key}" value="{n}"> {n}</label>'
            for n in range(1, 6)
        )
        rows.append(f"<div>{label}: {options}</div>")
    rows.append(
        '<input type="text" placeholder="Notes: mispronounced words, odd stress…">'
    )
    return f'<div class="rate" data-clip="{clip_id}">{"".join(rows)}</div>'


def render_page(results: list[SceneResult]) -> str:
    e = html.escape
    sections = []
    for r in results:
        script_rows = "".join(
            f"<tr><td>{e(l['speaker'])}</td><td>{e(l['voice'])}</td><td>{e(l['mood'])}</td><td>{e(l['text'])}</td></tr>"
            for l in r.script
        )
        status = (
            ""
            if r.script_ok
            else '<p class="err">The script changed the text, so the cast clips fall back to the narrator alone.</p>'
        )
        clips = []
        for v in r.variants:
            if v.error:
                body = f'<div class="err">{e(v.error)}</div>'
            else:
                match = (
                    f'<span class="{"low" if v.match and v.match < 0.9 else "muted"}">heard {v.match:.0%} of the words</span>'
                    if v.transcript
                    else ""
                )
                body = (
                    f'<audio controls preload="none" src="{e(v.file)}"></audio>'
                    f'<div class="muted">{v.seconds}s · {v.audio_tokens} audio tokens · {v.latency}s to make · {match}</div>'
                    + (
                        f"<details><summary>What the check heard</summary>{e(v.transcript)}</details>"
                        if v.transcript
                        else ""
                    )
                    + _rating(f"{r.id}/{v.name}")
                )
            clips.append(
                f'<div class="v"><div><strong>{e(v.description)}</strong></div><div>{body}</div></div>'
            )
        sections.append(
            f"<h2>{e(r.id)}</h2><p class='muted'>{e(r.about)}</p>"
            f"<p class='fi'>{e(r.finnish)}</p><p class='en'>{e(r.english)}</p>{status}"
            f"<details><summary>Performance script</summary><table><tr><th>Speaker</th><th>Voice</th><th>Mood</th><th>Text</th></tr>{script_rows}</table></details>"
            + "".join(clips)
        )
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Narration listening test</title>"
        f"<style>{PAGE_STYLE}</style></head><body><h1>Narration listening test</h1>"
        "<p>Listen to each clip and rate it from 1 (poor) to 5 (native speaker quality). Ratings are saved in this "
        "browser; press the button at the end to copy them.</p>"
        + "".join(sections)
        + f"<p><button id='copy'>Copy ratings as JSON</button></p><script>{RATING_SCRIPT}</script></body></html>"
    )


if __name__ == "__main__":
    main()
