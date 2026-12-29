# Sanora - AI-Powered Finnish Language Tutor

**Sanora** teaches Finnish through short interactive stories. Each day a new story
is generated, and learners play through it in Finnish. Each learner reply is reviewed
for grammar and vocabulary before the story moves on. The stories are aimed at adult
beginners (CEFR A1).

Sanora runs on AWS. Its two AI agents are LangGraph graphs hosted on
**Amazon Bedrock AgentCore**:

- The **Story Designer** writes one new story every night. The story is designed to
  use as many curriculum grammar concepts as possible.
- The **Tutor** plays that story with each learner. It tells the story in Finnish,
  reviews every reply, and guides the learner from one story decision to the next.

The web app lives in a separate repository,
[sanora-frontend](https://github.com/Savidude/sanora-frontend). It is a React + Vite
app hosted on AWS Amplify.

## How it works

### The learner's experience

1. **Pick a story.** The calendar shows every story for the month and the learner's
   progress in each: not started, in progress, or complete. It also shows the grammar
   concepts each story uses. Stories are filed by Helsinki calendar day.
2. **Read the story in Finnish.** Each Tutor message is in simple Finnish. Each word
   has an English gloss the learner can tap to see, and harder phrases also get a
   short English note shown under them. The full English text and 3–5 one-word hint
   words come with every message.
3. **Listen to the scene.** Every Tutor message can be played as spoken Finnish,
   with a narrator, a separate voice for each character and a tone that fits the
   moment. It plays at 0.75× speed by default, with a toggle for normal speed.
4. **Reply in Finnish.** The learner writes what they want to do next. Sanora first
   returns a **review** of the reply: whether it is correct, with feedback,
   corrections and an explanation. Then it **continues the story**.
5. **Ask about the feedback.** The learner can ask a follow-up question about any
   review, such as "why is it *minulla* and not *minä*?", and gets an answer in
   English with Finnish examples.
6. **Finish the story.** When the learner has made every decision, the story's
   ending is shown. Learners can leave and come back later: the conversation history
   is saved and the session resumes where they left off.

### Daily story generation (Story Designer)

At midnight Helsinki time, EventBridge Scheduler invokes the `story-designer` Lambda,
which then:

1. Asks Amazon Nova 2 Lite for a short opening scene in simple English. The Lambda
   samples the ingredients (genre, setting, protagonist, hook and opening style) and
   shows the model the most recent openings, so that stories don't repeat. The
   opening talks to the reader as "you" and says what they want or need to do.
2. Invokes the **Story Designer** AgentCore runtime with that opening.
3. Stores the result: the story's turns go to S3, and the story's metadata and
   per-grammar-concept results go to DynamoDB, indexed by month and by identified
   concept.

Inside the agent ([agents/story_designer/](agents/story_designer/)), two LLMs act the
story out turn by turn, a narrator and a protagonist who stands in for the learner.
Other models check each narrator draft:

```
initialise_story
  └─► narrator_variation ×3 (temperatures 0.2 / 0.5 / 0.9)
        ├─► inspector ×3 (finds the grammar concepts each draft uses)       ┐ in parallel,
        └─► consistency_checker ×3 (does the draft fit the story so far?)  ┘ per draft
              └─► decider (drops drafts that fail the check, then keeps the one
                           covering the most new concepts)
                    ├─► aggregator (updates coverage, decides when to wind down)
                    └─► protagonist_turn (plays the learner's reply)
                          └─► summarizer (one {event, decision} summary per turn,
                                          plus the updated story facts)
                                └─► check_ending ─► next turn | narrator_epilogue ─► wrap_story
```

| Role | Model |
|---|---|
| Narrator and epilogue | `gpt-oss-120b` (Bedrock; `NARRATOR_MODEL_ID` overrides it) |
| Protagonist (stands in for the learner) | Amazon Nova Micro (Bedrock) |
| Grammar inspector | `gemini-3.1-flash-lite-preview` |
| Consistency checker | Qwen3 235B (Bedrock) |
| Turn summarizer | Claude Haiku 5.5 (Anthropic API) |
| Title | Amazon Nova Micro (Bedrock) |

A few safeguards keep the stories coherent:

- **Complication arcs** ([narration/complications.py](agents/story_designer/narration/complications.py)):
  the story is split into 4-turn arcs. Each arc after the first brings one
  complication that makes the opening's main goal harder, develops it and resolves
  it, so the story stays one story.
- **Story facts** ([narration/story_facts.py](agents/story_designer/narration/story_facts.py)):
  the summarizer keeps a short list of the cast (role and status) and the facts that
  are true now. Code merges each update, so a person's role never changes. Every
  character is shown the list.
- **Consistency checker**: lists the ways a draft contradicts the story, each backed
  by quotes that code confirms, and the decider prefers drafts with no problems.
- **Leaked-reasoning guard** ([narration/leaked_reasoning.py](agents/story_designer/narration/leaked_reasoning.py)):
  catches the narrator's planning text ("We need to…") before it reaches the story,
  and retries.

[agents/story_designer/CLAUDE.md](agents/story_designer/CLAUDE.md) explains each of
these in detail, with the measurements behind the model choices.

The curriculum is in
[agents/story_designer/curriculum/](agents/story_designer/curriculum/). It has 7
levels, with 23 grammar concepts in total (for example personal pronouns, negative
sentences, locative cases and the simple past tense), plus word categories such as
greetings, weekdays, colours and places in town.

The story winds down once fewer than `WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD` concepts
are left uncovered and it has reached `MIN_STORY_TURNS`, or when the turn cap
(`MAX_STORY_TURNS`) forces it. The wind-down lasts `WIND_DOWN_TURN_LIMIT` turns, and
then the narrator writes an epilogue. The output contract,
`StoryDesignerResponse`, holds the opening scenario, a title, the ending, the per-turn
`story_states` and the grammar coverage.

### Playing a story (Tutor)

The Tutor ([agents/tutor/](agents/tutor/)) receives the day's story: the opening,
each turn's *event* and *expected learner action*, and the ending. It then runs the
story as a conversation. Each session's state is checkpointed to DynamoDB, with a
30-day TTL.

A learner turn runs in **two steps**, so that the review appears before the story
continues:

```
continue:  learner message ─► reviewer ─► (review returned)

advance:   state_evaluator ─┬─► facilitator ────────────┐
                            ├─► force_decision_gate ─►  │
                            │     fallback_facilitator ─┤─► translator ─┬─► annotator ─► (Finnish message)
                            │       ▲ │ (nudges only)   │               └─► severity ─► (score, server only)
                            │       │ ▼                 │
                            │     nudge_checker ────────┤
                            └─► story_ending ───────────┘
```

| Node | Model | Job |
|---|---|---|
| `reviewer` | Gemini 3.8 Flash | Checks the learner's Finnish and gives corrections and explanations. Also puts the learner's whole message into English, which the story continues from |
| `state_evaluator` | Amazon Nova 2 Lite | Decides whether the learner chose the story's expected action |
| `facilitator` | Claude Haiku 5.5 | Narrates the next event in English and asks for the next decision |
| `force_decision_gate` | none (a fixed rule) | After `TUTOR_NUDGES_BEFORE_FORCE` nudges (default 2), completes the expected action for the learner so the story never gets stuck |
| `fallback_facilitator` | Claude Haiku 5.5 | Writes a nudge, a small in-story obstacle that steers toward the expected action, or the narration when the action is forced |
| `nudge_checker` | GPT-OSS 120B | Checks a nudge against the rest of the story, which its writer does not see. A nudge that conflicts with a later event is rewritten once; if that also fails, only its question is shown |
| `story_ending` | none | Shows the Story Designer's ending after the last decision |
| `translator` | Gemini 3.5 Flash Lite | Translates the English narration into plain A1 Finnish. A translation too short to cover the whole message is tried again, the last time with Gemini 3.8 Flash |
| `annotator` | Gemini 3.8 Flash | Gives each Finnish word, or a few words read together (`minulla on`, "I have"), its English in context, marks it as a gloss (shown on tap) or, for hard words, help (shown under the word), and picks 3–5 hint words. Code places each annotated word or phrase in the text as character offsets, so the Finnish itself is never rewritten. If no usable annotation comes back after two tries, the message is shown plain. |
| `severity` | Gemini 3.8 Flash; GPT-OSS 120B for `is_related` | Scores every learner message on two things, in two parallel calls: how serious its mistakes are, from 0 (correct, no call needed), then 1 (a slip) to 5 (meaning lost), following `prompts/severity.md`; and whether it responds to the story at all (`is_related`), following `prompts/relatedness.md`. Runs beside the annotator so that the story does not wait for it. Both are kept in the state as `message_score` and returned to the messaging Lambda with the `advance` response, but the Lambda leaves them out of its API responses. A value whose call failed is null |

When LangSmith is configured, tracing for the Tutor is turned on.

### Messaging API

A containerized FastAPI app ([deployment-stacks/lambdas/server/](deployment-stacks/lambdas/server/))
runs on Lambda behind API Gateway, with a Cognito authorizer. It:

- links each public session ID to the Cognito user and to a private AgentCore runtime
  session ID;
- loads the day's story from DynamoDB and S3, and passes it to the Tutor;
- saves every user and Tutor message, so that conversations can be rebuilt and
  resumed;
- answers follow-up questions about feedback through Gemini directly (`/clarify`);
- narrates each Tutor message in Finnish, with a voice per character and a tone
  for each line, using Gemini TTS (`/audio`). A `narration-worker` Lambda makes the
  audio in the background as soon as the message is written. It also reads the
  learner's corrected replies when they [listen to a finished
  story](#listening-to-a-finished-story);
- awards experience points (XP) for learner messages and for reading scenes aloud (see
  [Experience points](#experience-points-xp)).

## Architecture

```
┌────────────────────────────────────────────────────────────────────────────┐
│                              AWS (eu-central-1)                            │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  Amplify (sanora-frontend)                                                 │
│        │                                                                   │
│        ▼                                                                   │
│  API Gateway (REST, Cognito authorizer) ──► Cognito User Pool              │
│        │                                                                   │
│        ▼                                                                   │
│  messaging-service Lambda (FastAPI) ─┬───► DynamoDB: sessions, history, XP │
│        │                             ├───► DynamoDB stories + S3 stories   │
│        │                             ├───► DynamoDB narration-table        │
│        │                             ├───► S3 narration audio (signs links)│
│        │                             └───► narration-worker Lambda (async) │
│        │                                     ├─► Gemini TTS                │
│        │                                     ├─► DynamoDB narration-table  │
│        │                                     └─► S3 narration audio        │
│        ▼                                                                   │
│  AgentCore: Tutor runtime ──► DynamoDB checkpoints                         │
│                                                                            │
│  EventBridge Scheduler (00:00 Helsinki)                                    │
│        │                                                                   │
│        ▼                                                                   │
│  story-designer Lambda ─┬───► AgentCore: Story Designer runtime            │
│                         └───► DynamoDB stories + S3 stories                │
│                                                                            │
│  Secrets Manager: GeminiApiKey, AnthropicApiKey, LangSmithApiKey           │
│  SSM Parameter Store: /sanora/* (shared config across stacks)              │
│  Bedrock: Nova, gpt-oss, Qwen3 models                                      │
│  Gemini API (outside AWS): reviewer, translator, inspector, /clarify,      │
│                            narration                                       │
│  Anthropic API (outside AWS): Claude Haiku 5.5 for the facilitator, nudges │
│                            and story summaries                             │
└────────────────────────────────────────────────────────────────────────────┘

GitHub Actions (push to main) ─► cdk deploy AgentsStack ─► AgentMessagingStack ─► FrontendStack
```

### CDK stacks

| Stack | Creates |
|---|---|
| **AgentsStack** | The Story Designer and Tutor container images (linux/arm64, built by CDK); both AgentCore runtimes and their execution role; the Tutor checkpoint table; the `GeminiApiKey` and `LangSmithApiKey` secrets; SSM parameters holding the runtime ARNs |
| **AgentMessagingStack** | The Cognito user pool and client; the stories table (`DateIndex`, `IdentifiedConceptIndex`), session table, conversation history table and `learner-xp-table`; the `sanora-stories-bucket-<env>` bucket; the messaging Lambda and REST API (100 s timeout); the `narration-worker` Lambda (its own image, 150 s timeout) with an error alarm, and the `narration-table` (status and voices, kept 7 days) and the private `sanora-narration-audio-bucket-<env>` bucket (audio deleted after 8 days); the story-designer Lambda (10 min timeout) with its daily schedule and an error alarm |
| **FrontendStack** | An Amplify app connected to the frontend GitHub repo, with Cognito and API settings read from SSM |

### Repository layout

```
sanora/
├── agents/                         # AgentCore agents (uv project)
│   ├── story_designer_agent.py     # Story Designer entrypoint
│   ├── tutor_agent.py              # Tutor entrypoint (initialize / continue / advance)
│   ├── common/                     # Shared logger
│   ├── Dockerfile                  # Story Designer image
│   ├── Dockerfile.tutor            # Tutor image
│   ├── langgraph.json              # Both graphs, for `langgraph dev`
│   ├── story_designer/
│   │   ├── CLAUDE.md               # How the Story Designer works, in detail
│   │   ├── graph.py, state.py, characters.py
│   │   ├── nodes/                  # narrator, inspector, consistency_checker, decider, ...
│   │   ├── narration/              # Complication arcs, story facts, leaked-reasoning guard
│   │   ├── models/                 # Pydantic models used inside the graph
│   │   ├── prompts/                # Markdown prompts
│   │   ├── curriculum/level_*/     # Grammar concepts and word categories
│   │   ├── evals/                  # Grammar coverage evaluation (calls real models)
│   │   └── tests/
│   └── tutor/
│       ├── graph.py, state.py, models.py
│       ├── nodes/                  # reviewer, translator, facilitator, ...
│       ├── prompts/
│       └── tests/
├── packages/sanora-contracts/      # Shared models and helpers (agents ⇄ Lambdas):
│                                   #   story and Tutor contracts, gloss stripping,
│                                   #   the narration request and table layout
├── deployment-stacks/              # AWS CDK app
│   ├── app.py
│   ├── shared_resource_config.py   # Resource names and SSM parameter paths
│   ├── stack_agents/
│   ├── stack_agent_messaging/
│   ├── stack_frontend/
│   └── lambdas/
│       ├── server/                 # Messaging API (FastAPI + Mangum)
│       ├── narration_worker/       # Makes each Tutor message's audio (Gemini TTS)
│       └── story_designer/         # Daily story generation handler
├── examples/
│   ├── story_retrieval/            # Scripts that query stored stories
│   └── narration_spike/            # The listening test that chose the TTS model and voices
└── .github/workflows/              # deploy-cdk-stacks.yml
```

## API reference

Every endpoint except `/health` needs a Cognito user-pool token
(`Authorization: Bearer <id token>`). Sessions belong to the user who created them,
and a user cannot see another user's sessions.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/v1/daily/select/calendar/{YYYY-MM}` | The month's stories and the caller's progress in each (`active` / `complete` / `inactive`, current state, `session_id`, grammar concepts) |
| `POST` | `/api/v1/daily/chat/initialize` | Starts a session for a date's story and returns the first Tutor message and a `session_id` |
| `POST` | `/api/v1/daily/chat/continue` | Reviews a learner message and returns `response_review` and a `message_id` |
| `POST` | `/api/v1/daily/chat/advance` | Continues the story after the reviewed message and returns the next Tutor message |
| `POST` | `/api/v1/daily/chat/clarify` | Answers a question about the review of one message (`message_id`) |
| `POST` | `/api/v1/daily/chat/read-aloud` | Awards XP for a scene the learner has read aloud |
| `GET` | `/api/v1/daily/chat/history?session_id=…` | Rebuilds a session's conversation |
| `GET` | `/api/v1/daily/chat/audio?session_id=…&message_id=…` | The narration of one message: a temporary MP3 link, or `pending` while it is being made |
| `GET` | `/api/v1/xp` | The caller's total XP and level |
| `GET` | `/health` | Health check |

### Starting a session

```json
POST /api/v1/daily/chat/initialize
{ "date": "2026-11-14" }
```

The response has a `session_id`, which every later request in the session needs.
Each Tutor message (`TutorResponse`) has these fields:

| Field | Meaning |
|---|---|
| `message` | Plain Finnish text |
| `annotations` | `{start, end, english, kind}` for words of `message`, in order and without overlaps. `message[start:end]` is the word and `english` its meaning in context. `kind` is `gloss` (shown when the word is tapped) or `help` (hard words only, shown under the word straight away); never both. Null on messages stored before annotations existed, whose `message` has the English inline instead (`sana[[word]](help)`). |
| `message_en` | The English original |
| `hints` | 3–5 `{finnish, english}` words (none if the annotator failed) |
| `current_story_state` / `total_story_states` | Progress through the story |
| `story_complete` | True once the ending has been shown |
| `response_review` | The review of the learner's last message (null on the first message) |

`/initialize` and `/advance` also return the message's `message_id` (null if it
could not be stored), which `/audio` takes. `/history` lists it on Tutor messages.
`/advance` also returns `xp`, described under
[Experience points](#experience-points-xp).

### Learner turns: continue, then advance

Each learner turn takes two requests, so that the client can show the review while
the story continues:

1. `POST /continue` with `{"session_id": "...", "message": "Minä olen opiskelija"}`
   reviews the message and returns only the review.
2. `POST /advance` with `{"session_id": "..."}` continues the story and returns the
   next Tutor message. It also repeats the turn's `response_review`.

Call `/advance` as soon as `/continue` returns. Each review contains:

- `feedback`;
- `translation_en` (only when the message is correct);
- `error_details`: the mistake, corrections and an explanation. Null when the
  message is correct;
- `corrected_message`: the whole message in correct Finnish. `error_details` only
  corrects the sentences with mistakes. Null on reviews stored before it existed.

Both endpoints return `409 Conflict` when a request does not fit the current turn.
The body's `detail.conflict` field says which case applies:

| `conflict` | Returned by | Meaning |
|---|---|---|
| `advance_pending` | `/continue` | A reviewed message is still waiting for `/advance`. |
| `nothing_to_advance` | `/advance` | There is no reviewed message to advance. |
| `advance_in_progress` | `/advance` | Another request is still advancing the story. |

```json
{"detail": {"conflict": "advance_in_progress", "message": "The story is still advancing; try again shortly"}}
```

A turn is not lost when a request fails, because the message waits for `/advance`
until its story message has been produced. To recover:

- If `/continue` fails or times out, call `/advance`. A `nothing_to_advance`
  conflict means the message was never reviewed, so send it to `/continue` again.
- If `/advance` fails, call `/advance` again. It resumes the turn from the step that
  failed. On `advance_in_progress`, wait a few seconds and retry.

### Listening to a finished story

The learner can listen to a completed story from start to end: every Tutor message in
the usual voices, and each of their replies, corrected, in a voice of its own. It works
for 7 days from *starting* the story.

- `/history`, and the `/advance` that ends the story, return `replay_until`: when
  listening ends. It is null if the story is not complete, was started too long ago, or
  has a message that can't be read, such as a mistake reviewed before
  `corrected_message` existed.
- The client plays the messages in order, asking `/audio` for each `message_id`.
- A reply's audio is made the first time `/audio` is asked for it, so nothing is spent on
  replies nobody listens to. The client asks two messages ahead, which gives it time to be
  made. Once the 7 days have passed, `/audio` returns 404 for replies.

The rules are in `v1/service/story_audio.py`.

### Experience points (XP)

`/advance` returns what the learner's message earned, their new total and their level:

```json
"xp": {
  "earned": 8,
  "total": 153,
  "level": { "number": 3, "xp_into_level": 3, "xp_for_next_level": 150 },
  "leveled_up": true
}
```

`xp` is null on `/initialize`, or if awarding failed, which never stops the story.
`/history` gives the same amount as `xp_earned` on the Tutor message that follows the
learner's, and `GET /api/v1/xp` returns `total` and `level`.

`XP = 2 × different words (at most 12) × accuracy`, with halves rounded up:

| Severity | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| Accuracy | 100% | 90% | 75% | 50% | 25% | 0% |

- A message that has nothing to do with the story earns 0.
- Replaying a story earns XP again, but the same message (ignoring case, punctuation
  and spacing) earns XP only once per story.
- If the severity could not be scored, a mistake counts as severity 1.

**Reading aloud:** when the learner has read a scene to its end, the client sends how many
of its words were recognised (without the skipped ones):

```json
POST /api/v1/daily/chat/read-aloud
{ "session_id": "...", "message_id": "...", "words_read": 24 }
```

It earns 1 XP for every 4 words, up to 10 XP per scene. The response is the same as `xp`
above, plus `scene_xp`: all that reading this scene has earned in the session, which
`/history` gives as `reading_xp` on the Tutor message.

- Reading the same text again in the same story, or in a replay, earns only what it adds
  to the best earlier reading.
- The browser recognises the speech, so the server can't tell whether a scene was really
  read. It counts the words in its own copy of the scene and limits `words_read` to that,
  and gives nothing for more than 4 words per second since the scene was written, so a
  made-up reading never earns more than a perfect one.
- It is safe to send again after a failure.

The rules are in `v1/service/xp/rules.py`. `learner-xp-table` holds each learner's
`TOTAL`, an `AWARD#<message_id>` for each paid message, a `MESSAGE#<story_id>#<hash>` for
each text that has earned XP in a story, and a `READING#<story_id>#<hash>` with the most
that reading a scene has earned. Each award and the total are written in one transaction.

**Levels:** everyone starts at level 1, and going from level N to N + 1 costs `50 × N` XP,
so level 2 starts at 50 XP in total, level 3 at 150 and level 10 at 2,250. There is no
highest level. `leveled_up` is true only on the award that reached the level. Levels are
worked out from the total in `v1/service/xp/levels.py` and never stored, so changing the
curve changes everyone's level at once, and making it harder demotes people.

### Clarifying feedback

```json
POST /api/v1/daily/chat/clarify
{ "session_id": "...", "message_id": "...", "question": "Why is it 'olen' here?" }
```

`message_id` comes from `/continue`, and `/history` also lists it. The endpoint
returns `409` if that message has no stored review.

### Listening to a scene

```
GET /api/v1/daily/chat/audio?session_id=...&message_id=...
```

`message_id` is a Tutor message's ID from `/initialize`, `/advance` or `/history`.
The audio is made in the background right after the message is written and takes
15–20 seconds, so the answer is one of:

| `status` | Meaning |
|---|---|
| `ready` | `audio_url` is a link to the MP3, valid until `expires_at` (1 hour) |
| `pending` | Still being made: ask again in about 2 seconds |
| `unavailable` | It could not be made (3 attempts failed) |

The endpoint returns `404` if the message is not a Tutor message in the caller's
session, and `503` if narration is not configured or its storage can't be reached.
It also works for completed stories. A failed attempt, or one that has
been pending for more than 3 minutes, is started again when the audio is asked for.

How the audio is made ([deployment-stacks/lambdas/narration_worker/](deployment-stacks/lambdas/narration_worker/README.md)): the
messaging Lambda claims the message and invokes the worker asynchronously with the
message's text (`sanora_contracts.NarrationRequest`). The worker strips any inline glosses (older messages), Gemini
Flash splits the scene into lines with a speaker and a mood for each, each new
character gets a voice that is kept for the whole session, and
`gemini-3.8-flash-lite-tts` reads every line in one request. The result is stored
as MP3. Narration status and the session's voices live in their own table,
`narration-table` (`NARRATION#<message_id>`, `NARRATION_CAST`), and expire after a
week; audio asked for later is made again. The layout both Lambdas rely on is in
`sanora_contracts.narration`. Set
`NARRATION_PREFETCH=false` on the messaging Lambda to make audio only when it is
asked for. [examples/narration_spike/](examples/narration_spike/) is the listening
test that chose the model and voices.

### Testing the deployed API

```bash
API_URL=$(aws ssm get-parameter --name /sanora/apigw/messaging_service_url \
  --query Parameter.Value --output text)

curl -X POST ${API_URL}api/v1/daily/chat/initialize \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your-cognito-jwt-token" \
  -d '{"date": "2026-11-14"}'
```

When the server runs locally, interactive API docs are at `/docs` (Swagger UI) and
`/redoc`.

## AWS deployment guide

### Prerequisites

- An AWS account with Bedrock AgentCore available, and Bedrock model access for
  Amazon Nova (Micro, 2 Lite), OpenAI gpt-oss-120b and Qwen3 235B. The stacks
  are built for `eu-central-1`: several clients and the `eu.*` model IDs assume that
  region.
- The AWS CLI, configured with credentials.
- Python 3.12+, Node.js 18+, and the AWS CDK CLI (`npm install -g aws-cdk`).
- Docker that can build for both linux/arm64 and linux/amd64 (buildx with QEMU).
  CDK builds the AgentCore images for arm64 and the Lambda images for amd64, so one
  of the two is always emulated.
- A Google Gemini API key.
- Optional: a LangSmith API key, for tracing the Tutor.
- A fork of [sanora-frontend](https://github.com/Savidude/sanora-frontend), and a
  GitHub personal access token (classic) with the `repo` and `admin:repo_hook`
  scopes so that Amplify can connect to it. Export it before deploying, and never
  commit it:

  ```bash
  export GITHUB_TOKEN="your-github-personal-access-token"
  ```

  The token is needed for every `cdk` command, not only for FrontendStack, because
  the whole app is synthesized each time.

### Step 1: Set the environment parameter

```bash
aws ssm put-parameter \
  --name "/sanora/env" \
  --value "dev" \
  --type "String" \
  --description "Sanora deployment environment" \
  --region $CDK_DEFAULT_REGION
```

Use `dev`, `stg` or `prd`. The value is used in the stories bucket name and the
LangSmith environment.

### Step 2: Deploy the AgentsStack

```bash
git clone https://github.com/Savidude/sanora.git
cd sanora/deployment-stacks

export ACCOUNT_ID="your-account-id"
export CDK_DEFAULT_REGION="eu-central-1"

pip install -r requirements.txt
cdk bootstrap aws://$ACCOUNT_ID/$CDK_DEFAULT_REGION   # first time only

# First time only. AgentsStack uses this secret but does not create it, and both
# agents fail without it.
aws secretsmanager create-secret --name AnthropicApiKey \
  --secret-string "your-anthropic-api-key" --region $CDK_DEFAULT_REGION

cdk deploy AgentsStack
```

This deploy builds both agent images, pushes them to the CDK asset repository, and
creates both AgentCore runtimes.

### Step 3: Store the API keys

The runtimes read the Gemini and Anthropic keys from Secrets Manager when they start.
Each secret can hold either the plain key or JSON with an `api_key` field, or one named
`GEMINI_API_KEY` or `ANTHROPIC_API_KEY`. The Anthropic key was stored in Step 2.

```bash
aws secretsmanager put-secret-value --secret-id GeminiApiKey \
  --secret-string "your-gemini-api-key" --region $CDK_DEFAULT_REGION

# Optional, for Tutor tracing
aws secretsmanager put-secret-value --secret-id LangSmithApiKey \
  --secret-string "your-langsmith-api-key" --region $CDK_DEFAULT_REGION
```

### Step 4: Deploy the AgentMessagingStack

```bash
cdk deploy AgentMessagingStack
```

This stack creates Cognito, the DynamoDB tables, the stories bucket, the messaging
API, the narration worker with its table and audio bucket, and the scheduled
story-designer Lambda. The first story appears after the next
midnight (Helsinki time). To create one right away, invoke the Lambda by hand:

```bash
aws lambda invoke --function-name story-designer \
  --cli-read-timeout 660 /dev/stdout
```

Generating a story takes a few minutes.

### Step 5: Deploy the FrontendStack

In [deployment-stacks/shared_resource_config.py](deployment-stacks/shared_resource_config.py),
point the Amplify settings at your fork:

```python
amplify_github_repo_owner: str = "YourGitHubUsername"
amplify_github_repo_name: str = "sanora-frontend"
```

Then deploy:

```bash
cdk deploy FrontendStack
```

### Step 6: Add the Amplify URL to Cognito

Find the app URL under **AWS Amplify → SanoraFrontendApp → main**, then add it to
the user pool client's callback and logout URLs:

```bash
AMPLIFY_URL="https://main.your-app-id.amplifyapp.com"
USER_POOL_ID=$(aws ssm get-parameter --name /sanora/cognito/user_pool_id \
  --query Parameter.Value --output text)
USER_POOL_CLIENT_ID=$(aws ssm get-parameter --name /sanora/cognito/user_pool_client_id \
  --query Parameter.Value --output text)

aws cognito-idp update-user-pool-client \
  --user-pool-id $USER_POOL_ID \
  --client-id $USER_POOL_CLIENT_ID \
  --callback-urls "http://localhost:3000" "$AMPLIFY_URL" \
  --logout-urls "http://localhost:3000" "$AMPLIFY_URL"
```

### Continuous deployment

[.github/workflows/deploy-cdk-stacks.yml](.github/workflows/deploy-cdk-stacks.yml)
runs on every push to `main`, and can also be run by hand for one stack or all of
them. It deploys only the stacks whose files changed, in the order
AgentsStack → AgentMessagingStack → FrontendStack. It needs these settings in
**Settings → Secrets and variables → Actions**:

| Name | Kind | Value |
|---|---|---|
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Secret | Deployment credentials |
| `AWS_ACCOUNT_ID` | Secret | Target account |
| `FRONTEND_GITHUB_TOKEN` | Secret | The GitHub token used by Amplify |
| `AWS_REGION` | Variable | For example `eu-central-1` |

## Local development

### Agents

The agents are a [uv](https://docs.astral.sh/uv/) project. From `agents/`:

```bash
uv sync
cp .env.example .env    # AWS credentials, GEMINI_API_KEY, ANTHROPIC_API_KEY, optional LangSmith settings
```

To run both graphs in LangGraph Studio:

```bash
uv run --with "langgraph-cli[inmem]" langgraph dev
```

In `langgraph dev`, the Tutor graph runs without the DynamoDB checkpointer. Locally
the agents read `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` directly. In AWS they get only
`GEMINI_API_KEY_SECRET_ARN` and `ANTHROPIC_API_KEY_SECRET_ARN`, and fetch the keys
themselves.

To run the unit tests (no network needed):

```bash
uv pip install pytest
.venv/bin/python -m pytest -q tutor/tests story_designer/tests
```

To measure the Story Designer's grammar coverage on a fixed set of openings (this
calls Bedrock, Gemini and the Anthropic API, so it costs money), see
[story_designer/evals/grammar_coverage.py](agents/story_designer/evals/grammar_coverage.py):

```bash
GEMINI_API_KEY_SECRET_ARN=GeminiApiKey ANTHROPIC_API_KEY_SECRET_ARN=AnthropicApiKey \
  .venv/bin/python -m story_designer.evals.grammar_coverage --label baseline --runs 2 \
  --out results.json
```

### Messaging API

```bash
cd deployment-stacks/lambdas/server
pip install -r requirements.txt
pip install -e ../../../packages/sanora-contracts   # if not already installed

export TUTOR_AGENT_RUNTIME_ARN="..."
export STORY_DESIGNER_TABLE_NAME="stories-table"
export STORY_DESIGNER_BUCKET_NAME="sanora-stories-bucket-dev"
export TUTOR_SESSION_TABLE_NAME="tutor-sessions-table"
export CONVERSATION_HISTORY_TABLE_NAME="tutor-conversation-history-table"
export LEARNER_XP_TABLE_NAME="learner-xp-table"   # optional: without it, no XP is awarded
export GEMINI_API_KEY="..."            # or GEMINI_API_KEY_SECRET_NAME=GeminiApiKey
# Optional: narration. Without these, /audio answers 503 and nothing is prefetched.
export NARRATION_TABLE_NAME="narration-table"
export NARRATION_AUDIO_BUCKET_NAME="sanora-narration-audio-bucket-dev"
export NARRATION_WORKER_FUNCTION_NAME="narration-worker"

uvicorn main:app --reload --port 8000
```

Locally, API Gateway does not add the Cognito claims, so authenticated endpoints
return `401` unless the request carries an `aws.event` with
`requestContext.authorizer.claims.sub`.

### Lambda unit tests

Each Lambda has its own requirements and tests (no network needed). From
`deployment-stacks/lambdas/server`, `deployment-stacks/lambdas/narration_worker` or
`deployment-stacks/lambdas/story_designer`:

```bash
uv run --no-project --python 3.12 --with-requirements requirements.txt \
  --with pytest --with httpx --with ../../../packages/sanora-contracts \
  python -m pytest -q tests
```

If uv keeps serving an older build of `sanora-contracts` (an ImportError for a name
that does exist), put `PYTHONPATH=../../../packages/sanora-contracts/src` in front of
the command.

### Querying stored stories

[examples/story_retrieval/](examples/story_retrieval/) has scripts that list stories
by date, or find stories in which given grammar concepts were identified.

## Configuration reference

### Agent runtime environment (set by AgentsStack)

| Variable | Runtime | Meaning |
|---|---|---|
| `GEMINI_API_KEY_SECRET_ARN` | Both | Secret holding the Gemini key |
| `ANTHROPIC_API_KEY_SECRET_ARN` | Both | Secret holding the Anthropic key |
| `WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD` | Story Designer | Start the ending when fewer than this many concepts are still uncovered (3) |
| `WIND_DOWN_TURN_LIMIT` | Story Designer | Number of turns in the ending (3) |
| `MAX_STORY_TURNS` | Story Designer | Maximum number of turns in a story (30) |
| `MIN_STORY_TURNS` | Story Designer | The ending never starts before this many turns, unless the turn cap forces it (15) |
| `NARRATOR_MODEL_ID` | Story Designer | Optional, not set by the stack: a Bedrock model ID to use instead of gpt-oss-120b |
| `TUTOR_CHECKPOINT_TABLE_NAME` | Tutor | DynamoDB table for LangGraph checkpoints |
| `TUTOR_NUDGES_BEFORE_FORCE` | Tutor | Nudges before the expected action is forced (default 2) |
| `LANGSMITH_*` | Tutor | Tracing settings; the API key comes from `LANGSMITH_API_KEY_SECRET_ARN` |

### Lambda environment (set by AgentMessagingStack)

| Variable | Lambda | Meaning |
|---|---|---|
| `TUTOR_AGENT_RUNTIME_ARN` | messaging | The Tutor runtime |
| `STORY_DESIGNER_TABLE_NAME`, `STORY_DESIGNER_BUCKET_NAME` | messaging, story-designer | Where stories are stored |
| `STORY_DESIGNER_RUNTIME_ARN` | story-designer | The Story Designer runtime |
| `TUTOR_SESSION_TABLE_NAME`, `CONVERSATION_HISTORY_TABLE_NAME` | messaging | Sessions and saved messages |
| `LEARNER_XP_TABLE_NAME` | messaging | XP awards and totals |
| `GEMINI_API_KEY_SECRET_NAME` | messaging, narration-worker | Secret holding the Gemini key |
| `NARRATION_TABLE_NAME`, `NARRATION_AUDIO_BUCKET_NAME` | messaging, narration-worker | Narration status and voices; the MP3s |
| `NARRATION_WORKER_FUNCTION_NAME` | messaging | The worker it starts for each new scene |
| `NARRATION_PREFETCH` | messaging | `true`: make audio as soon as a scene is written; `false`: only when it is asked for |

### Secrets Manager

| Secret | Used by |
|---|---|
| `GeminiApiKey` | Story Designer inspector; Tutor reviewer, translator, annotator and severity; `/clarify`; scene narration |
| `LangSmithApiKey` | Tutor tracing (optional) |

### SSM parameters

| Path | Set by |
|---|---|
| `/sanora/env` | You (Step 1) |
| `/sanora/agentcore/story_designer_agent_runtime_arn` | AgentsStack |
| `/sanora/agentcore/tutor_agent_runtime_arn` | AgentsStack |
| `/sanora/cognito/user_pool_id` | AgentMessagingStack |
| `/sanora/cognito/user_pool_client_id` | AgentMessagingStack |
| `/sanora/apigw/messaging_service_url` | AgentMessagingStack |

Resource names are defined in
[deployment-stacks/shared_resource_config.py](deployment-stacks/shared_resource_config.py).

## Troubleshooting

- **No story for today (`404` from `/initialize`).** The daily run may not have
  happened yet, or it failed. Check the `StoryDesignerErrorsAlarm` alarm and the
  `story-designer` Lambda logs, then invoke the Lambda by hand. Failed runs are not
  retried automatically, to avoid storing a duplicate story.
- **The agent fails with "GEMINI_API_KEY environment variable is not set" or a
  secret error.** Make sure `GeminiApiKey` has a value (Step 3) and that
  `AnthropicApiKey` exists (Step 2).
- **"CloudWatch Logs role ARN must be set".** Redeploy `AgentMessagingStack`. The
  stack already orders the API Gateway account role before the stage.
- **Cognito sign-in redirects fail.** Make sure the Amplify URL is in the client's
  callback URLs (Step 6).
- **`409` from `/continue` or `/advance`.** See
  [Learner turns](#learner-turns-continue-then-advance) for how to recover.
- **A scene's narration is `unavailable`, or stays `pending`.** Check the
  `NarrationWorkerErrorsAlarm` alarm and the `/aws/lambda/narration-worker` logs.
  The status item in `narration-table` keeps the last error. Narration items expire
  after a week, and the next `/audio` request then tries again with fresh attempts.
  See [the worker's README](deployment-stacks/lambdas/narration_worker/README.md#failures-and-retries).

## Cleanup

```bash
cdk destroy FrontendStack
cdk destroy AgentMessagingStack
cdk destroy AgentsStack
```

`cdk destroy` keeps the DynamoDB tables that hold learner and story data (stories,
sessions, history, XP and checkpoints). It deletes `narration-table`, whose contents can
be made again. It can only delete the stories and narration audio buckets when they
are empty. Delete the kept tables and empty the buckets by hand if you want
everything removed.

## Costs

The main costs are model usage and AgentCore compute:

- one story per day, generated with many Bedrock calls and Gemini calls;
- several model calls per learner turn;
- two Gemini calls per Tutor message for narration (the performance script and
  the speech). Audio is made for every scene as it is written, whether or not it is
  played; set `NARRATION_PREFETCH=false` to make it only when a learner presses play.

API Gateway, Lambda, DynamoDB (on-demand), S3, Cognito, Amplify, Secrets Manager
and EventBridge Scheduler cost very little at low traffic.

## Contributing

Contributions are welcome! Please feel free to submit issues or pull requests.

1. Fork the repository
2. Create a feature branch (`git checkout -b feature/amazing-feature`)
3. Commit your changes (`git commit -m 'Add amazing feature'`)
4. Push to the branch (`git push origin feature/amazing-feature`)
5. Open a Pull Request

## License

This project is licensed under the MIT License - see the LICENSE file for details.

**Tervetuloa opiskelemaan suomea! (Welcome to learning Finnish!)** 🇫🇮
