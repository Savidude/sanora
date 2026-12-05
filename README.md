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
   has an English gloss, written like `ojentaa[[hands]]`, and harder phrases also get
   a short English note in parentheses. The full English text and 3–5 one-word hint
   words come with every message.
3. **Reply in Finnish.** The learner writes what they want to do next. Sanora first
   returns a **review** of the reply: `correct`, `minor` or `incorrect`, with
   feedback, corrections and an explanation. Then it **continues the story**.
4. **Ask about the feedback.** The learner can ask a follow-up question about any
   review, such as "why is it *minulla* and not *minä*?", and gets an answer in
   English with Finnish examples.
5. **Finish the story.** When the learner has made every decision, the story's
   ending is shown. Learners can leave and come back later: the conversation history
   is saved and the session resumes where they left off.

### Daily story generation (Story Designer)

At midnight Helsinki time, EventBridge Scheduler invokes the `story-designer` Lambda,
which then:

1. Asks Amazon Nova 2 Lite for a short opening scene in simple English, built around
   a random variation seed.
2. Invokes the **Story Designer** AgentCore runtime with that opening.
3. Stores the result: the story's turns go to S3, and the story's metadata and
   per-grammar-concept results go to DynamoDB, indexed by month and by identified
   concept.

Inside the agent ([agents/story_designer/](agents/story_designer/)), two LLMs act the
story out turn by turn:

```
initialise_story
  └─► narrator_variation ×3 (temperatures 0.2 / 0.5 / 0.9)
        └─► inspector ×3 (finds the grammar concepts each draft uses)
              └─► decider (keeps the draft that covers the most new concepts)
                    ├─► aggregator (updates coverage, decides when to wind down)
                    └─► protagonist_turn (plays the learner's reply)
                          └─► summarizer (one {event, decision} summary per turn)
                                └─► check_ending ─► next turn | narrator_epilogue ─► wrap_story
```

| Role | Model |
|---|---|
| Narrator and epilogue | `gpt-oss-20b` (Bedrock) |
| Protagonist (stands in for the learner) | Amazon Nova Micro (Bedrock) |
| Grammar inspector | `gemini-3.1-flash-lite-preview` |
| Turn summarizer | Claude Haiku 4.5 (Bedrock) |
| Title | Amazon Nova Micro (Bedrock) |

The curriculum is in
[agents/story_designer/curriculum/](agents/story_designer/curriculum/). It has 7
levels, with 23 grammar concepts in total (for example personal pronouns, negative
sentences, locative cases and the simple past tense), plus word categories such as
greetings, weekdays, colours and places in town.

Once few concepts are left uncovered, or the turn cap is near, the story winds down
for a few turns and the narrator writes an epilogue. The output contract,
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
                            │     fallback_facilitator ─┤─► translator ─► (Finnish message)
                            └─► story_ending ───────────┘
```

| Node | Model | Job |
|---|---|---|
| `reviewer` | Gemini 3.8 Flash | Grades the learner's Finnish and gives corrections and explanations |
| `state_evaluator` | Amazon Nova 2 Lite | Decides whether the learner chose the story's expected action |
| `facilitator` | Claude Haiku 4.5 | Narrates the next event in English and asks for the next decision |
| `force_decision_gate` | none (a fixed rule) | After `TUTOR_NUDGES_BEFORE_FORCE` nudges (default 2), completes the expected action for the learner so the story never gets stuck |
| `fallback_facilitator` | Claude Haiku 4.5 | Writes a nudge, a small in-story obstacle that steers toward the expected action, or the narration when the action is forced |
| `story_ending` | none | Shows the Story Designer's ending after the last decision |
| `translator` | Gemini 3.5 Flash Lite | Translates the English narration into A1 Finnish with glosses and hint words |

When LangSmith is configured, tracing for the Tutor is turned on.

### Messaging API

A containerized FastAPI app ([deployment-stacks/lambdas/server/](deployment-stacks/lambdas/server/))
runs on Lambda behind API Gateway, with a Cognito authorizer. It:

- links each public session ID to the Cognito user and to a private AgentCore runtime
  session ID;
- loads the day's story from DynamoDB and S3, and passes it to the Tutor;
- saves every user and Tutor message, so that conversations can be rebuilt and
  resumed;
- answers follow-up questions about feedback through Gemini directly (`/clarify`).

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
│  messaging-service Lambda (FastAPI) ──────► DynamoDB: sessions, history    │
│        │                     │                                             │
│        │                     └────────────► DynamoDB stories + S3 stories  │
│        ▼                                          ▲                        │
│  AgentCore: Tutor runtime ──► DynamoDB          │                          │
│                               checkpoints       │                          │
│                                                   │                        │
│  EventBridge Scheduler (00:00 Helsinki)           │                        │
│        │                                          │                        │
│        ▼                                          │                        │
│  story-designer Lambda ──► AgentCore: Story Designer runtime               │
│                                                                            │
│  Secrets Manager: GeminiApiKey, LangSmithApiKey                            │
│  SSM Parameter Store: /sanora/* (shared config across stacks)              │
│  Bedrock: Nova, Claude Haiku, gpt-oss models                               │
└────────────────────────────────────────────────────────────────────────────┘

GitHub Actions (push to main) ─► cdk deploy AgentsStack ─► AgentMessagingStack ─► FrontendStack
```

### CDK stacks

| Stack | Creates |
|---|---|
| **AgentsStack** | The Story Designer and Tutor container images (linux/arm64, built by CDK); both AgentCore runtimes and their execution role; the Tutor checkpoint table; the `GeminiApiKey` and `LangSmithApiKey` secrets; SSM parameters holding the runtime ARNs |
| **AgentMessagingStack** | The Cognito user pool and client; the stories table (`DateIndex`, `IdentifiedConceptIndex`), session table and conversation history table; the `sanora-stories-bucket-<env>` bucket; the messaging Lambda and REST API (100 s timeout); the story-designer Lambda (10 min timeout) with its daily schedule and an error alarm |
| **FrontendStack** | An Amplify app connected to the frontend GitHub repo, with Cognito and API settings read from SSM |

### Repository layout

```
sanora/
├── agents/                         # AgentCore agents (uv project)
│   ├── story_designer_agent.py     # Story Designer entrypoint
│   ├── tutor_agent.py              # Tutor entrypoint (initialize / continue / advance)
│   ├── Dockerfile                  # Story Designer image
│   ├── Dockerfile.tutor            # Tutor image
│   ├── langgraph.json              # Both graphs, for `langgraph dev`
│   ├── story_designer/
│   │   ├── graph.py, state.py, characters.py
│   │   ├── nodes/                  # narrator, inspector, decider, aggregator, ...
│   │   ├── prompts/                # Markdown prompts
│   │   ├── curriculum/level_*/     # Grammar concepts and word categories
│   │   └── tests/
│   └── tutor/
│       ├── graph.py, state.py, models.py
│       ├── nodes/                  # reviewer, translator, facilitator, ...
│       ├── prompts/
│       └── tests/
├── packages/sanora-contracts/      # Shared Pydantic models (agents ⇄ Lambdas)
├── deployment-stacks/              # AWS CDK app
│   ├── app.py
│   ├── shared_resource_config.py   # Resource names and SSM parameter paths
│   ├── stack_agents/
│   ├── stack_agent_messaging/
│   ├── stack_frontend/
│   └── lambdas/
│       ├── server/                 # Messaging API (FastAPI + Mangum)
│       └── story_designer/         # Daily story generation handler
├── examples/story_retrieval/       # Scripts that query stored stories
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
| `GET` | `/api/v1/daily/chat/history?session_id=…` | Rebuilds a session's conversation |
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
| `message` | Finnish text with `[[gloss]]` annotations |
| `message_en` | The English original |
| `hints` | 3–5 `{finnish, english}` words |
| `current_story_state` / `total_story_states` | Progress through the story |
| `story_complete` | True once the ending has been shown |
| `response_review` | The review of the learner's last message (null on the first message) |

### Learner turns: continue, then advance

Each learner turn takes two requests, so that the client can show the review while
the story continues:

1. `POST /continue` with `{"session_id": "...", "message": "Minä olen opiskelija"}`
   reviews the message and returns only the review.
2. `POST /advance` with `{"session_id": "..."}` continues the story and returns the
   next Tutor message. It also repeats the turn's `response_review`.

Call `/advance` as soon as `/continue` returns. Each review contains:

- `result`: `correct`, `minor` or `incorrect`;
- `feedback`;
- `translation_en` (only when the message is correct);
- `error_details`: the mistake, corrections and an explanation (only when it is not
  correct).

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

### Clarifying feedback

```json
POST /api/v1/daily/chat/clarify
{ "session_id": "...", "message_id": "...", "question": "Why is it 'olen' here?" }
```

`message_id` comes from `/continue`, and `/history` also lists it. The endpoint
returns `409` if that message has no stored review.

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
  Amazon Nova (Micro, 2 Lite), Claude Haiku 4.5 and OpenAI gpt-oss-20b. The stacks
  are built for `eu-central-1`: several clients and the `eu.*` model IDs assume that
  region.
- The AWS CLI, configured with credentials.
- Python 3.12+, Node.js 18+, and the AWS CDK CLI (`npm install -g aws-cdk`).
- Docker with linux/arm64 build support (buildx or QEMU on x86 machines), because
  CDK builds the AgentCore images for arm64.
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
cdk deploy AgentsStack
```

This deploy builds both agent images, pushes them to the CDK asset repository, and
creates both AgentCore runtimes.

### Step 3: Store the API keys

The runtimes read the Gemini key from Secrets Manager when they start. The secret
can hold either the plain key or JSON with a `GEMINI_API_KEY` or `api_key` field.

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
API and the scheduled story-designer Lambda. The first story appears after the next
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
cp .env.example .env    # AWS credentials, GEMINI_API_KEY, optional LangSmith settings
```

To run both graphs in LangGraph Studio:

```bash
uv run --with "langgraph-cli[inmem]" langgraph dev
```

In `langgraph dev`, the Tutor graph runs without the DynamoDB checkpointer. Locally
the agents read `GEMINI_API_KEY` directly. In AWS they get only
`GEMINI_API_KEY_SECRET_ARN` and fetch the key themselves.

To run the unit tests (no network needed):

```bash
uv pip install pytest
.venv/bin/python -m pytest -q tutor/tests story_designer/tests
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
export GEMINI_API_KEY="..."            # or GEMINI_API_KEY_SECRET_NAME=GeminiApiKey

uvicorn main:app --reload --port 8000
```

Locally, API Gateway does not add the Cognito claims, so authenticated endpoints
return `401` unless the request carries an `aws.event` with
`requestContext.authorizer.claims.sub`.

### Querying stored stories

[examples/story_retrieval/](examples/story_retrieval/) has scripts that list stories
by date, or find stories in which given grammar concepts were identified.

## Configuration reference

### Agent runtime environment (set by AgentsStack)

| Variable | Runtime | Meaning |
|---|---|---|
| `GEMINI_API_KEY_SECRET_ARN` | Both | Secret holding the Gemini key |
| `WIND_DOWN_GRAMMAR_CONCEPT_THRESHOLD` | Story Designer | Start the ending when fewer than this many concepts are still uncovered (3) |
| `WIND_DOWN_TURN_LIMIT` | Story Designer | Number of turns in the ending (5) |
| `MAX_STORY_TURNS` | Story Designer | Maximum number of turns in a story (30) |
| `TUTOR_CHECKPOINT_TABLE_NAME` | Tutor | DynamoDB table for LangGraph checkpoints |
| `TUTOR_NUDGES_BEFORE_FORCE` | Tutor | Nudges before the expected action is forced (default 2) |
| `LANGSMITH_*` | Tutor | Tracing settings; the API key comes from `LANGSMITH_API_KEY_SECRET_ARN` |

### Secrets Manager

| Secret | Used by |
|---|---|
| `GeminiApiKey` | Story Designer inspector; Tutor reviewer and translator; `/clarify` |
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
  secret error.** Make sure `GeminiApiKey` has a value (Step 3).
- **"CloudWatch Logs role ARN must be set".** Redeploy `AgentMessagingStack`. The
  stack already orders the API Gateway account role before the stage.
- **Cognito sign-in redirects fail.** Make sure the Amplify URL is in the client's
  callback URLs (Step 6).
- **`409` from `/continue` or `/advance`.** See
  [Learner turns](#learner-turns-continue-then-advance) for how to recover.

## Cleanup

```bash
cdk destroy FrontendStack
cdk destroy AgentMessagingStack
cdk destroy AgentsStack
```

`cdk destroy` keeps the DynamoDB tables (stories, sessions, history and checkpoints).
It can only delete the stories bucket when the bucket is empty. Delete the tables
and empty the bucket by hand if you want everything removed.

## Costs

The main costs are model usage and AgentCore compute:

- one story per day, generated with many Bedrock calls and Gemini calls;
- several model calls per learner turn.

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
