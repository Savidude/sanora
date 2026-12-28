# Narration worker

The `narration-worker` Lambda turns one Tutor message into spoken Finnish. Each
character gets their own voice, and every line is read in a mood that fits the
moment. It also reads the learner's own replies, corrected, in one voice kept
for them (see [Learner replies](#learner-replies)). The result is an MP3 in the narration audio bucket. The learner presses
play in the frontend and hears the scene as it appears on screen, minus the
English hints.

The worker runs in the background. It never answers a learner directly, and
nothing waits for it to finish. Making one scene's audio takes about 15–20
seconds. The messaging Lambda therefore starts the worker as soon as the Tutor
writes a scene, so the audio is usually ready before the learner asks for it.
Replies are only made when asked for, as many learners never listen to them.

- [Where it fits](#where-it-fits)
- [The request](#the-request)
- [How one message becomes audio](#how-one-message-becomes-audio)
- [What it stores](#what-it-stores)
- [Failures and retries](#failures-and-retries)
- [Deployment and configuration](#deployment-and-configuration)
- [Code layout](#code-layout)
- [Making changes](#making-changes)
- [Tests and running it locally](#tests-and-running-it-locally)

## Where it fits

Two Lambdas share the work. The messaging Lambda (`../server`) decides *when*
audio should be made and tells the client where it is. This worker *makes* it.

```
 Learner's app              Messaging Lambda (../server)            narration-worker
 ─────────────              ────────────────────────────            ────────────────
 POST /initialize  ───────► Tutor writes the scene
   or /advance              record_turn saves it with a message_id
                            NARRATION#<id> := pending (attempt 1)
                            lambda.invoke(InvocationType=Event,  ─► handler(event)
                                          NarrationRequest)          strip glosses
 ◄──── scene + message_id                                            performance script
                                                                     voices for new characters
                                                                     Gemini TTS (one request)
                                                                     WAV → MP3 → S3
                                                                     NARRATION#<id> := ready
 GET /audio?session_id&message_id
                   ───────► read NARRATION#<id>
                            ready   → presigned S3 link (1 h)
 ◄──── audio_url            pending → "pending" (app polls every 2 s)
                            missing / failed / stale / expired → invoke again
                            3 attempts used → "unavailable"
```

The split keeps the two Lambdas apart:

- **Dependencies:** the worker alone depends on the speech SDK (`google-genai`
  3.9, needed for per-line speaker and mood) and the MP3 encoder (`lameenc`).
  The messaging Lambda stays on the `google-genai` version `/clarify` uses.
- **Data access:** the worker can only reach the narration table. It never
  sees the learners' conversations, because the messaging Lambda sends the
  message text in the request.
- **Shared layout:** both Lambdas get the item keys, the S3 key and the request
  model from
  [`sanora_contracts.narration`](../../../packages/sanora-contracts/src/sanora_contracts/narration.py),
  so they cannot disagree about where things are stored.

## The request

The worker's event is a
[`NarrationRequest`](../../../packages/sanora-contracts/src/sanora_contracts/narration.py),
sent by the messaging Lambda as JSON:

```json
{
  "user_sub": "4f1c…",
  "session_id": "d2a9…",
  "message_id": "8b7e5c0f2a4d4e1b9c3a6f0e1d2c3b4a",
  "message": "Vartija[[guard]] katsoo[[looks]] sinua[[at you]]. \"Seis[[stop]]!\" hän[[he]] huutaa[[shouts]]. (he shouts)",
  "message_en": "The guard looks at you. \"Stop!\" he shouts."
}
```

| Field | Meaning |
|---|---|
| `user_sub`, `session_id` | The learner and the session. Together they name the DynamoDB partition and the S3 folder. |
| `message_id` | The Tutor message, as `record_turn` stored it. |
| `role` | `tutor` (the default) for a scene, or `learner` for a learner's reply. |
| `message` | For a learner's reply, the whole message corrected. For a scene, the Finnish message as stored in the history. It is plain Finnish, except on messages stored before annotations existed, which have the **glosses inline**. The worker strips those itself. |
| `message_en` | The English original, if the Tutor produced one. It only helps the script model tell who speaks and how. It is never read aloud. |

The model rejects unknown fields and empty IDs or messages. A bad event fails
validation in `handler` before anything is written. No status update happens in
that case, so the message stays `pending` until the messaging Lambda treats it
as stale (see [Failures and retries](#failures-and-retries)).

## How one message becomes audio

[`main.handler`](main.py) validates the event and calls
[`Narrator.narrate`](service/narrator.py), which runs these steps in order.

### Learner replies

When the learner listens to a finished story, their replies are read too. The
messaging Lambda sends each one with `role: "learner"` the first time the client
asks for its audio. The reply is a single line in `LEARNER_VOICE`
([`service/voices.py`](service/voices.py)), which neither the narrator nor any
character uses. Steps 1–4 are therefore skipped: there are no glosses, no
script and no cast. Synthesis, encoding, storage and retries are the same.

### 1. Strip the glosses

The Tutor now stores plain Finnish and sends its English help separately, as
`annotations`. Messages stored before that have the English inside the Finnish:
`istuutuu[[sits down]](sits down)`.
[`strip_glosses`](../../../packages/sanora-contracts/src/sanora_contracts/glosses.py)
removes both kinds and collapses whitespace, so the narration says exactly the
Finnish the learner reads. On a plain message it only collapses whitespace,
apart from removing any text in parentheses; the translator is told not to use
parentheses. A message that is nothing but glosses leaves no text, and the
worker fails it.

### 2. Load the session's cast

`NarrationStore.get_cast` reads the session's `NARRATION_CAST` item. It maps
every character who has spoken so far in this session to their voice, gender
and age. Reading the cast first keeps each character's voice the same from
scene to scene.

### 3. Write the performance script

[`make_script`](service/script.py) asks `gemini-3.8-flash` (temperature 0, JSON
output matching the `Script` model) to split the scene into consecutive lines.
Each line has a speaker and a mood:

```json
{
  "characters": [{ "name": "Vartija", "gender": "male", "age": "adult" }],
  "lines": [
    { "speaker": "Narrator", "text": "Vartija katsoo sinua.", "mood": "tense, watchful" },
    { "speaker": "Vartija", "text": "\"Seis!\"", "mood": "stern, shouting" },
    { "speaker": "Narrator", "text": "hän huutaa.", "mood": "tense" }
  ]
}
```

The prompt's rules:

- **The Narrator** reads everything outside quotation marks: dialogue tags, the
  closing question, and written notes or signs.
- **Quoted speech** goes to the character who says it, named in Finnish the way
  the story names them ("Vartija", "Liisa").
- **"You" (sinä)** is the listener and never speaks.
- **Known characters** must reuse the exact name they already have in the cast,
  so that "Vartija" in scene 4 gets the same voice as in scene 1.
- **The text is copied exactly**, and each mood is 2–5 English words.

The prompt is filled in a single pass, so braces inside the story never act as
template fields.

**The text check.** The model's lines are joined and compared with the Finnish,
ignoring whitespace. If even one word or punctuation mark differs, the script
is thrown away and the **Narrator reads the whole scene** in a neutral mood.
The same happens if the request fails or returns bad JSON. The audio is then
plainer but still matches the screen, so `make_script` never raises. Its second
return value says whether the script came from the model, and the log line
reports it.

### 4. Give new characters a voice

[`assign_voices`](service/voices.py) gives a voice to every speaking character
who is not in the cast yet. This includes speakers the script used but forgot to
list; those count as `unknown` gender, `adult`.

- **The Narrator** is always `Charon`, the narrator from the "Full cast with
  moods (Flash Lite TTS)" clips chosen in the listening test
  ([examples/narration_spike](../../../examples/narration_spike/)).
- **Other characters** draw from Gemini's prebuilt voices, grouped by gender and
  age:

  | | young | adult | old |
  |---|---|---|---|
  | female | Leda, Laomedeia, Aoede | Despina, Erinome, Callirrhoe | Gacrux, Vindemiatrix |
  | male | Puck, Fenrir, Zubenelgenubi | Orus, Alnilam, Achird | Algenib, Sadaltager |

  There are no child voices, so children get a `young` voice. An `unknown`
  gender may take a female or a male voice of that age.

- **The choice is deterministic:** the first free voice that fits, then any free
  voice. A voice is shared only when all 16 are taken, which a daily story never
  comes close to.

New members are saved with `add_cast_members`. Each one is written with
`if_not_exists`, so a character who got a voice in the meantime (from another
message's narration) keeps it. The worker then reads the cast back and uses
what is stored, not what it just chose.

### 5. Synthesize the scene

[`GeminiSynthesizer`](service/gemini_synthesizer.py) reads **the whole scene in
one request** to `gemini-3.8-flash-lite-tts` (language `fi-FI`), every speaker
included. Each script line becomes its own text part carrying
`speech_metadata`:

- **`speaker`:** who reads the line, matched to a voice in the multi-speaker
  voice config. A scene with only one speaker uses a plain single-voice config
  instead.
- **`style`:** the line's mood plus a fixed pace, for example
  `"stern, shouting; speak clearly, a little slower than normal conversation"`.
  The frontend plays the audio at 0.75× by default, with a toggle for normal speed.

Per-line speaker and style is only accepted by the `v1alpha` API version, which
`tts_client` selects. Each request has a 50 s timeout. A 429, 500 or 503 is
retried once after 2 s; any other error fails the attempt. Gemini returns WAV
or raw 16-bit PCM (with the sample rate in the MIME type); `to_wav` turns either
into WAV and measures its length.

Nothing outside `gemini_synthesizer.py` knows which provider is used. The rest
of the worker sees only the [`Synthesizer`](service/synthesizer.py) protocol:
`synthesize(lines, voices) -> Audio(wav, seconds)`.

### 6. Encode as MP3

[`wav_to_mp3`](service/encoding.py) encodes mono MP3 at 64 kbps with `lameenc`
(no ffmpeg needed). A 16 s scene shrinks from about 770 KB to about 130 KB,
which matters for learners on mobile data.

### 7. Store the audio and mark it ready

The MP3 is uploaded to `narration/<user_sub>/<session_id>/<message_id>.mp3`
(`audio/mpeg`, `Cache-Control: private, max-age=86400`). Then the message's
status item is set to `ready` with the S3 key and the audio length, and any
earlier error is removed. The handler returns
`{"status": "ready", "message_id": …}`; nothing reads that, because the
invocation is asynchronous.

A single info log line sums up each narration: characters, lines, speakers,
audio seconds, MP3 size, whether the script came from the model, and the time
taken.

## What it stores

Narration items live in their own table, `narration-table`, with one partition
per session: `PK = USER#<user_sub>#SESSION#<session_id>`, the same key format
as the conversation history. The partition key itself ties every item to its
owner. Everything in the table can be made again, so it has no point-in-time
recovery and is deleted with the stack.

| Item | Written by | Attributes |
|---|---|---|
| `SK = NARRATION#<message_id>` | Messaging Lambda claims it as `pending` and counts `attempts`. The worker sets `ready` or `failed`. | `status`, `attempts`, `updated_at` (ISO 8601), `expires_at`; `s3_key` and `seconds` once ready; `error` (first 500 characters) once failed |
| `SK = NARRATION_CAST` | Worker only | `cast`: a map of character name → `{voice, gender, age}`; `expires_at` |

The audio itself goes in the private bucket `sanora-narration-audio-bucket-<env>`.
The worker can only write to the bucket. The messaging Lambda can only read it
and hands out presigned links that expire after an hour.

### How long it is kept

Narration is kept for a week. Audio asked for after that is simply made again.

- **Items:** every write sets `expires_at` to a week ahead
  (`narration_expires_at(now)`, epoch seconds), and DynamoDB TTL deletes the
  item after that. A status item therefore lasts a week from its last attempt
  or from when its audio was stored. The cast lasts a week from when a
  character was last added; if it expires mid-story, later characters simply
  get voices again.
- **Audio:** the bucket deletes MP3s after 8 days, one day longer than the
  items. A status item always expires before its audio, so a link handed out
  just before the item expires still works for its full hour.
- **Late deletion:** TTL can delete an item days after `expires_at`. The
  messaging Lambda treats an item past `expires_at` as gone: it deletes it
  (only if no other request renewed it) and starts over with fresh attempts.
  It never links audio that may already be gone.

## Failures and retries

The worker never retries a whole scene by itself (`retry_attempts=0`). Any
exception in steps 1–7 is logged, written to the status item as `failed` with
the error, and re-raised. The raise makes it count towards the Lambda's Errors
metric. The learner's next `GET /audio` then starts a new attempt, up to three
in total.

| What goes wrong | What happens |
|---|---|
| The script model changes the text, errors or times out | No failure: the Narrator reads the whole scene in one voice |
| Gemini TTS answers 429 / 500 / 503 | Retried once after 2 s; a second failure fails the attempt |
| Any other TTS error, or no audio in the response | `failed`; retried on the next `/audio` |
| DynamoDB or S3 error | Raised as `NarrationStoreError`; `failed`; retried on the next `/audio` |
| The message has no Finnish after stripping glosses | `failed` (`ValueError`) |
| Marking `failed` itself fails, the event is invalid, or the Lambda times out or is killed | The item stays `pending`. After 3 minutes (longer than the worker's timeout) the messaging Lambda treats it as stale and starts again |
| Three attempts have failed | `/audio` answers `unavailable`, and the app says "The narration isn't available for this scene." |

Two requests can't start the same work twice. The messaging Lambda's claim is
a conditional write that fails when the audio is ready or a fresh attempt is
already pending.

**Time budget.** The function has 150 s. The worst case is the script request
(30 s timeout) plus two TTS requests (50 s each) plus the 2 s retry pause, which
is about 132 s. A normal scene takes 15–20 s.

## Deployment and configuration

The function is defined in
[`agent_messaging_stack.py`](../../stack_agent_messaging/agent_messaging_stack.py)
(`_create_narration_worker_resources`). It is built from this directory's
[Dockerfile](Dockerfile) for `linux/amd64`. The build context leaves out the
other Lambdas' folders and this one's `tests/`. The image installs
`sanora-contracts` first, checks that it imports, then installs
[requirements.txt](requirements.txt).

| Setting | Value |
|---|---|
| Function name | `narration-worker` |
| Memory / timeout | 512 MB / 150 s |
| Async retries / max event age | 0 / 15 minutes |
| Role | `SanoraNarrationWorkerRole`: CloudWatch Logs, read/write on the narration table only, put on the audio bucket, read on the Gemini secret |
| Alarm | `NarrationWorkerErrorsAlarm`: 5 or more errors in an hour |
| Invoked by | The messaging Lambda (`lambda:InvokeFunction`), from `NARRATION_WORKER_FUNCTION_NAME` |

Environment variables:

| Variable | Purpose |
|---|---|
| `NARRATION_TABLE_NAME` | Where the status and cast items live (`narration-table`) |
| `NARRATION_AUDIO_BUCKET_NAME` | Where the MP3s go |
| `GEMINI_API_KEY_SECRET_NAME` | The Secrets Manager secret with the Gemini key (plaintext, or JSON with `GEMINI_API_KEY` or `api_key`) |
| `GEMINI_API_KEY` | Optional. Used directly instead of the secret, for local runs |

The clients, the key and the `Narrator` are built once per container and reused
by warm invocations. A failed key lookup isn't cached, so a transient Secrets
Manager error doesn't stick.

On the messaging Lambda, `NARRATION_PREFETCH=false` turns off starting the
worker after each scene. Audio is then made only when `/audio` is first called.

## Code layout

| File | What it does |
|---|---|
| [main.py](main.py) | Lambda entry point: validates the event, builds the clients once per container |
| [service/narrator.py](service/narrator.py) | `Narrator`: runs steps 1–7 and records a failure before re-raising |
| [service/script.py](service/script.py) | The performance script prompt, the text check and the Narrator-only fallback |
| [service/voices.py](service/voices.py) | Voice pool, `NARRATOR_VOICE`, `assign_voices`, `voices_for` |
| [service/synthesizer.py](service/synthesizer.py) | The `Synthesizer` protocol |
| [service/gemini_synthesizer.py](service/gemini_synthesizer.py) | Gemini TTS: request building, retry, PCM → WAV |
| [service/encoding.py](service/encoding.py) | WAV → MP3 |
| [service/store.py](service/store.py) | `NarrationStore`: status updates, the cast, the S3 upload |
| [service/gemini.py](service/gemini.py) | The Gemini key (env var or Secrets Manager) and the text client |
| [models/narration.py](models/narration.py) | `Character`, `ScriptLine`, `Script`, `CastMember`, `Audio`, `NARRATOR` |
| [exceptions.py](exceptions.py) | `GeminiConfigurationError`, `NarrationStoreError` |
| [config/logger.py](config/logger.py) | Logging setup shared by the Lambdas |

## Making changes

- **Another speech provider:** write a class with `synthesize(lines, voices) ->
  Audio` and return it from `_synthesizer()` in `main.py`. Voice names in
  `voices.py` are Gemini's, so a new provider needs its own pool. Existing
  sessions keep the voice names stored in their `NARRATION_CAST`.
- **Voices or pace:** edit `VOICE_POOL` / `NARRATOR_VOICE` in `voices.py`, or
  `PACE` in `gemini_synthesizer.py`. Use the listening test in
  `examples/narration_spike` to compare options before changing them here.
- **Models:** `SCRIPT_MODEL` in `script.py`, `TTS_MODEL` in
  `gemini_synthesizer.py`.
- **How long narration is kept:** `NARRATION_RETENTION` in
  `sanora_contracts.narration`, and `NARRATION_AUDIO_RETENTION` in the stack,
  which must stay at least a day longer.
- **The item layout or the request:** change `sanora_contracts.narration` and
  both Lambdas together. The two functions are updated in one CloudFormation
  deployment, so for a short while an old worker may get a new request. That
  attempt fails validation, stays `pending`, and is restarted after it goes
  stale.

## Tests and running it locally

The tests need no network or AWS access; Gemini, DynamoDB and S3 are faked. From
this directory:

```bash
uv run --no-project --python 3.12 --with-requirements requirements.txt \
  --with pytest --with ../../../packages/sanora-contracts \
  python -m pytest -q tests
```

If uv keeps serving an older build of `sanora-contracts` (an ImportError for a
name that does exist), put the source on the path instead:
`PYTHONPATH=../../../packages/sanora-contracts/src` in front of the same command.

[tests/conftest.py](tests/conftest.py) puts this directory on `sys.path`, as
the Lambda image does.

| Test file | Covers |
|---|---|
| `test_script.py` | Prompt filling, the text check, the Narrator fallback |
| `test_voices.py` | Voice choice by gender and age, no reuse, known voices kept |
| `test_gemini_synthesizer.py` | Single and multi-speaker requests, PCM → WAV, the retry |
| `test_store.py` | Status keys and values, error wrapping, cast merging, the upload |
| `test_narrator.py` | The whole pipeline with fakes, and failures being recorded |
| `test_main.py` | The handler, and invalid events being rejected |

To narrate one real message against the dev account, set the two names and a
Gemini key, then call the handler. This writes real items and an MP3 to dev, so
use a test user's session:

```bash
export NARRATION_TABLE_NAME=narration-table
export NARRATION_AUDIO_BUCKET_NAME=sanora-narration-audio-bucket-dev
export GEMINI_API_KEY=<your key>
uv run --no-project --python 3.12 --with-requirements requirements.txt \
  --with ../../../packages/sanora-contracts \
  python -c 'import json, sys, main; print(main.handler(json.load(sys.stdin), None))' \
  < request.json
```

Or invoke the deployed function the same way the messaging Lambda does:

```bash
aws lambda invoke --function-name narration-worker \
  --invocation-type Event --cli-binary-format raw-in-base64-out \
  --payload file://request.json /dev/stdout
```

Its logs are in the `/aws/lambda/narration-worker` log group.
