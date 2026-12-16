# Narration listening test (Phase 0)

Checks whether Gemini Flash TTS reads the tutor's Finnish scenes well enough
for the scene narration feature, before any of it is built.

`spike.py` takes the sample scenes in `scenes.py` (tutor messages with their
`[[gloss]]` and `(help)` markers), and for each one:

1. strips the glosses,
2. asks `gemini-3.8-flash` who reads each line and in what mood,
3. picks a voice per character from a small pool,
4. makes six clips with `gemini-3.8-flash-tts` / `-lite-tts`: the whole scene
   with each of four candidate narrator voices, and the full cast with moods,
5. transcribes each clip back and compares it with the text.

It writes `out/<scene>/<variant>.wav`, `out/results.json` and
`out/index.html`, a listening page with 1–5 ratings ("sounds native", "fits the
mood") that are saved in the browser and can be copied as JSON. `out/` is not
committed.

## Running it

From the repository root:

```bash
uv run --no-project --with "google-genai>=3.9" python examples/narration_spike/spike.py
uv run --no-project --with "google-genai>=3.9" python examples/narration_spike/spike.py --scenes cafe guard
```

`GEMINI_API_KEY` comes from the environment, or else from `agents/.env`. A
full run makes 36 clips (about 10 minutes of audio) and takes a few minutes.
`--scenes` reruns only those scenes and keeps the earlier results of the rest.
`--no-check` skips the transcription check.

## What to know

- Mood and speaker per line (`Part.speech_metadata`) needs `google-genai` 3.9
  or later and the `v1alpha` API version. The `v1` API rejects it. The agents'
  environment has 2.23, so this runs in its own `uv` environment.
- One request takes any number of speakers (six tested), so a scene never
  needs to be split.
- The transcription check is a helper, not the judge. It mishears numbers
  ("viisi" → "5") and names, and Gemini's safety filter sometimes blocks it by
  mistake (the `path` scene). A low match means "listen to this one", nothing
  more.
- Audio costs 25 tokens per second. The cost estimate assumes Gemini 2.5 Flash
  TTS pricing ($10 per million audio tokens); check the 3.8 price.
