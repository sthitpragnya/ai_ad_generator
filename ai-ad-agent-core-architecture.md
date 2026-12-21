# AI Ad Creation Agent — Core Architecture (HLD)

Scope: the core generation pipeline. Payments, subscriptions and credits are out of scope; seams for them are listed at the end.

Stack: Python, Django (ASGI), Temporal, Redis, RabbitMQ, React, Postgres, object storage (S3/GCS), video models (Veo, Kling).

## 1. Architecture overview

```mermaid
flowchart TD
    FE[React app<br/>brief, storyboard, preview] -->|REST + WebSocket| API[Django API<br/>Django Ninja + Channels]
    API -->|start workflow / signal / query| T[Temporal server]
    T --> LLM[LLM workers<br/>concepts, scripts, QC]
    T --> GEN[Media gen workers<br/>Veo, Kling, TTS]
    T --> REN[Render workers<br/>FFmpeg assembly]
    subgraph Infra[Shared infrastructure]
        PG[(Postgres<br/>source of truth)]
        RD[(Redis<br/>locks, cache, WS layer)]
        MQ[(RabbitMQ<br/>domain events)]
        OS[(Object storage<br/>clips, renders)]
    end
    API --- PG
    API --- RD
    LLM --- PG
    GEN --- OS
    REN --- OS
    GEN --> MQ
    REN --> MQ
    MQ --> API
```

## 2. Component responsibilities

| Component | Responsibility |
|---|---|
| Django (ASGI, Django Ninja, Channels) | Auth, workspaces, brand kits, projects, versioned storyboards, asset metadata. Starts workflows, sends signals, receives provider webhooks, pushes progress over WebSockets. Never runs generation itself. |
| Temporal | Orchestrates every multi-step, long-running, retryable step, including human-in-the-loop approval waits. Python workers via `temporalio`. |
| Redis | Channels layer for live progress; per-provider concurrency semaphores and token buckets; short-TTL caches (scraped pages, LLM outputs); idempotency keys. |
| RabbitMQ | Durable domain-event bus (`scene.rendered`, `render.completed`, `generation.usage`). Consumers: notifications, analytics, later the credits ledger. Not used for work dispatch, to avoid a second orchestrator competing with Temporal. |
| Postgres | Source of truth for all domain state. |
| Object storage | All media. Workflows pass URIs only, never bytes, to keep Temporal history small. |

### API framework decision

Django over FastAPI: async-heavy work lives in Temporal workers, so the API layer is CRUD, workflow start/signal, webhooks and WebSockets. Django brings the admin (inspect and re-trigger failed jobs), ORM and migrations, and auth. Django Ninja provides Pydantic schemas, type hints and OpenAPI inside Django.

Notes:

- Create the Temporal client once at ASGI startup and reuse it.
- Django's async ORM is partial; acceptable at this API's load.
- No ORM calls in workflow code (determinism). ORM access only in activities; sync activities run in a thread-pool executor after `django.setup()` in the worker process.
- Storyboard and scene Pydantic models live in a shared package imported by both the API and the workers.

## 3. Core workflow

`AdProjectWorkflow`, one per project version:

1. **Ingest brief.** Product URL, assets, audience, platform, duration, aspect ratios. Activity scrapes the URL and extracts a brand kit (logo, colours, claims).
2. **Concepts.** LLM generates 3–5 creative angles (hook, emotion, CTA).
3. **Wait for signal `concept_selected`.** Durable timer; can wait for days.
4. **Storyboard.** LLM produces structured JSON: scenes with shot prompt, camera, duration, VO line, on-screen text, text-to-video vs image-to-video.
5. **Wait for signal `storyboard_approved`.** User edits scenes in the React editor; each edit saves a new storyboard version in Django.
6. **Scene fan-out.** One `SceneWorkflow` child per scene, in parallel:
   - generate a keyframe image (consistency and brand control)
   - run the video model
   - QC with a vision LLM (prompt adherence, artifacts, mangled logo or text)
   - on QC failure, rewrite the prompt and retry up to N times, then flag the scene to the user
7. **Audio (parallel with step 6).** TTS voiceover, music track, timing aligned to scene durations.
8. **Assemble.** FFmpeg on a CPU task queue: stitch clips, transitions, burned-in captions, logo overlay, end card, audio mix.
9. **Variants.** Reframe and re-render to 9:16, 1:1 and 16:9.
10. **Edit loop.** Signal `regenerate_scene(scene_id, prompt)` re-runs only that child workflow, then reassembles. Use `continue_as_new` after K edits to cap history size.

## 4. Model provider layer

- `VideoProvider` interface: `submit`, `get_status`, `fetch_result`. Adapters for Veo and Kling.
- Router selects a provider by capability (duration limits, image-to-video support, aspect ratio), cost and current health; falls back to the other provider on failure.
- Async job pattern:
  - `submit` activity persists `provider_job_id` to Postgres before returning.
  - Completion arrives via provider webhook → Django → workflow signal, with a heartbeating polling activity as fallback.
- Concurrency: one Temporal task queue per provider with its own rate limits, backed by Redis semaphores (quotas are per API key, not per worker).
- Error classes:
  - Content-policy rejections: non-retryable; route to prompt rewrite or to the user.
  - 429s and timeouts: retryable with backoff.

## 5. Data model (core)

`Workspace` → `BrandKit`, `Project` → `Brief` → `Concept` → `Storyboard(version)` → `Scene` → `GenerationJob` → `Asset(version)` → `Render`

`GenerationJob` fields:

- provider and model
- params and prompt
- status
- `provider_job_id`
- idempotency key (`scene_id + storyboard_version + attempt`)
- latency
- raw usage units (seconds of video, resolution)

Assets are immutable; an edit creates a new version.

## 6. Real-time progress

- Django Channels with the Redis channel layer. Consider `RedisPubSubChannelLayer` (one publish per group, local delivery per process) over the default `RedisChannelLayer` (per-recipient fan-out inside Redis).
- Workers emit progress events to RabbitMQ; a consumer forwards them to Channels groups keyed by project.
- Channels is at-most-once with no ordering guarantees. On reconnect, the client fetches current project state from Postgres or a Temporal query. WebSocket events are hints, not the source of truth.

## 7. Seams for the payments and credits layer

- `reserve_budget` activity (no-op for now) before each expensive generation → later a credit hold.
- `settle_usage` activity after each generation → later the debit or hold release.
- Usage events on RabbitMQ from day one → the credits ledger becomes a new consumer.
- The idempotency key prevents Temporal retries from double-charging at the provider and the user.

## 8. Early decisions

- **Scene consistency.** Keyframe-first with image-to-video is the largest quality lever; keeps product and characters consistent across scenes.
- **QC retry budget.** Auto-retries cost provider money. Cap attempts and surface remaining attempts to the user.
- **Workflow versioning.** Use Temporal patching or worker versioning from day one; prompts and pipeline steps will change often and in-flight projects can run for days.
