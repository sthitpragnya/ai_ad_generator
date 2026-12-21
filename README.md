# Adgen — AI-assisted ad generation platform

Django (ASGI, Django Ninja) + Temporal + React. Requirements: `.claude/prds/ai-ad-generation-platform.prd.md`.
Architecture: `ai-ad-agent-core-architecture.md`.

**Milestone 1 (built):** invite-only multi-user workspaces — one workspace per user, many projects per
workspace, one brand kit per project, project-scoped asset uploads straight to Azure Blob Storage,
plus the Temporal / Redis / RabbitMQ skeleton.

## Run locally

Prereqs: Docker, [uv](https://docs.astral.sh/uv/), Node 20+.

```bash
cp .env.example .env            # set DJANGO_SECRET_KEY; defaults target the compose stack
make up                         # Postgres, Redis, RabbitMQ, Temporal (+UI :8080), Azurite
uv sync && make fe-install
make migrate                    # migrations + asset container + Blob CORS
make superuser                  # admin login for /admin
make api                        # Django on :8000
make worker                     # Temporal worker (system queue)
make fe-dev                     # app on http://localhost:5173
```

Invite a creator: `/admin` → **Allowed emails** → add the email. They register at `/register`.
Deactivating the entry signs them out on their next request and blocks login.

## Tests

`make test` (needs `make up`): backend/worker tests run against the real compose services
(Postgres, Azurite, RabbitMQ, Temporal) with coverage; frontend tests run in Vitest.

## Layout

| Path | What |
|---|---|
| `backend/accounts` | custom user (email login), invite allowlist, auth API |
| `backend/workspaces` | workspace + membership (one per user) |
| `backend/projects`, `backend/brandkits` | projects; exactly one brand kit per project |
| `backend/assets` | project-scoped assets, SAS upload/download, type/size/magic-byte checks |
| `backend/core` | tenancy scoping (`scoped()` → 404 across workspaces), auth, health, Temporal client, domain events |
| `workers/` | Temporal worker; ORM only in activities |
| `packages/adgen_shared` | schemas, task queues, workflow names, provider config shared by API and workers |
| `frontend/` | React + TanStack Query + React Router |

## Conventions

- Workflows never touch the ORM or do I/O; activities do. Gate workflow changes with
  `workflow.patched("<id>")` and record ids in `adgen_shared.temporal.PATCH_IDS`.
- Every domain query goes through `core.tenancy.scoped()`; other workspaces' objects are 404.
- File bytes never pass through Django: the browser PUTs to a create-only, blob-scoped SAS URL,
  then `/complete` validates size, content type and magic bytes.
- AI providers (from M2): Azure AI Foundry for all non-video calls, OpenRouter for video only.
