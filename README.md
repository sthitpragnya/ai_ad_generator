# Adgen — AI-assisted ad generation platform

Django (ASGI, Django Ninja, Channels) + Temporal + React. Turns a brief into a finished, downloadable
video ad: concepts → storyboard → per-scene keyframes and video → voiceover and final assembly.

Requirements: `.claude/prds/ai-ad-generation-platform.prd.md`. Architecture: `ai-ad-agent-core-architecture.md`.

## Status

| # | Milestone | What it gives a creator | State |
|---|---|---|---|
| 1 | Workspace | Invite-only login, one workspace per user, many projects, one brand kit per project, project-scoped asset uploads to Azure Blob | built |
| 2 | Concept & storyboard studio | Brief → concepts → storyboard; refine in loops; storyboard versions are append-only, any version can be restored or approved | built |
| 3 | Per-scene keyframes & video | Keyframes and 5–15 s clips per scene with vision QC; regenerate or refine one scene without touching the others | built |
| 4 | Finished ad | Approved clips + TTS voiceover, optional music, transitions, captions, titles, end card and watermark assembled by ffmpeg into one MP4 | built |
| 5 | Credits | Per-account allotment debited at actual AI cost, plus a global spend ceiling | not started (budget/usage seams exist) |

## Run locally

Prereqs: Docker, [uv](https://docs.astral.sh/uv/), Node 20+, and `ffmpeg` on the worker host (final-ad assembly).

```bash
cp .env.example .env            # set DJANGO_SECRET_KEY; defaults target the compose stack
make up                         # Postgres, Redis, RabbitMQ, Temporal (+UI :8080), Azurite
uv sync && make fe-install
make migrate                    # migrations + asset container + Blob CORS
make superuser                  # admin login for /admin
```

Then run each of these in its own terminal:

```bash
make api                        # Django ASGI on :8000 (HTTP + WebSockets)
make worker                     # Temporal workers: system, llm, image, video, tts, render queues
make relay                      # RabbitMQ studio.* events → project WebSockets (live job progress)
make fe-dev                     # app on http://localhost:5173 (proxies /api and /ws to :8000)
```

Health check: `curl localhost:8000/api/v1/health` reports database, Redis, storage, RabbitMQ and Temporal.

Invite a creator: `/admin` → **Allowed emails** → add the email. They register at `/register`.
Deactivating the entry signs them out on their next request and blocks login.

### AI providers

By default everything runs offline with deterministic fakes, so nothing is billed:

| Setting | `fake` (default) | Real |
|---|---|---|
| `LLM_PROVIDER` | canned concepts/storyboards | `azure`: Azure AI Foundry chat model |
| `MEDIA_PROVIDER` | placeholder images, clips, QC, TTS | `live`: Azure image + vision QC, OpenRouter video (`OPENROUTER_VIDEO_MODEL`), Azure TTS |

Real mode **spends money**. Azure is configured per model role with
`AZURE_OPENAI_{ENDPOINT,API_KEY,DEPLOYMENT}_<ROLE>` (roles `LLM VISION IMAGE TTS TRANSCRIBE`); the
per-role endpoint and key fall back to the shared `AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY`.
A TTS deployment written `voice:model` (e.g. `en-US-Ethan:MAI-Voice-2.1`) uses Azure Speech; a plain
name uses an OpenAI speech deployment. Cost estimates come from the `PRICE_*` settings;
`VIDEO_DAILY_SECONDS_CAP` and `STUDIO_MAX_JOBS_PER_USER_PER_DAY` limit spend. See `.env.example`.

## Tests

`make test` (needs `make up`): backend and worker tests run against the real compose services
(Postgres, Azurite, RabbitMQ, Temporal) with coverage; frontend tests run in Vitest. Live provider
tests are opt-in. `make lint` runs ruff. After API changes, `make gen-api-types` regenerates the
frontend's OpenAPI types.

## Layout

| Path | What |
|---|---|
| `backend/accounts` | custom user (email login), invite allowlist, auth API |
| `backend/workspaces` | workspace + membership (one per user) |
| `backend/projects`, `backend/brandkits` | projects; exactly one brand kit per project |
| `backend/assets` | project-scoped assets, SAS upload/download, type/size/magic-byte checks |
| `backend/studio` | brief, concepts, versioned storyboards, `GenerationJob`, WebSocket consumer + event relay |
| `backend/scenes` | per-scene keyframes and clips, QC results, scene board API |
| `backend/renders` | render settings, voice lines (TTS cache), render versions and the final ad |
| `backend/core` | tenancy scoping (`scoped()` → 404 across workspaces), auth, health, Temporal client, domain events |
| `workers/` | Temporal workflows and activities (studio, scenes, render); ORM only in activities |
| `workers/llm`, `workers/media` | provider clients (Azure, OpenRouter, TTS) with fakes; prompts; ffmpeg assembly |
| `packages/adgen_shared` | schemas, task queues, workflow names, provider config, timeline builder shared by API and workers |
| `frontend/` | React + TanStack Query + React Router: projects, brand kit, assets, studio, scenes, final ad |

## Conventions

- Workflows never touch the ORM or do I/O; activities do. Gate workflow changes with
  `workflow.patched("<id>")` and record ids in `adgen_shared.temporal.PATCH_IDS`.
- Each AI step is its own short workflow, tracked by a `GenerationJob`; progress is pushed over
  Channels WebSockets via the event relay.
- Every domain query goes through `core.tenancy.scoped()`; other workspaces' objects are 404.
- File bytes never pass through Django: the browser PUTs to a create-only, blob-scoped SAS URL,
  then `/complete` validates size, content type and magic bytes.
- AI providers: Azure AI Foundry for all non-video calls, OpenRouter for video only.
