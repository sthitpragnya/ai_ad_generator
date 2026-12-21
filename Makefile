.PHONY: up down migrate init-storage superuser api worker relay fe-install fe-dev gen-api-types test test-be test-fe lint

MANAGE = cd backend && uv run python manage.py

up:                ## start local infrastructure (Postgres, Redis, RabbitMQ, Temporal, Azurite)
	docker compose up -d

down:
	docker compose down

migrate:           ## apply migrations and configure the storage container + CORS
	$(MANAGE) migrate
	$(MANAGE) init_storage

superuser:
	$(MANAGE) createsuperuser

api:               ## Django API on :8000 (ASGI)
	cd backend && uv run uvicorn config.asgi:application --reload --port 8000

worker:            ## Temporal workers (system + llm task queues); LLM_PROVIDER=azure|fake
	uv run python -m workers.main

relay:             ## forward studio.* events from RabbitMQ to project WebSockets
	$(MANAGE) run_event_relay

fe-install:
	cd frontend && npm install

fe-dev:            ## Vite dev server on :5173 (proxies /api and /ws to :8000)
	cd frontend && npm run dev

gen-api-types:     ## regenerate frontend/src/api/schema.d.ts from the OpenAPI schema
	$(MANAGE) export_openapi_schema --api config.api.api --output ../frontend/openapi.json
	cd frontend && npx openapi-typescript openapi.json -o src/api/schema.d.ts

test: test-be test-fe

test-be:           ## backend + worker tests (needs `make up`) with coverage
	uv run pytest --cov --cov-report=term-missing:skip-covered

test-fe:
	cd frontend && npm test -- --run

lint:
	uv run ruff check backend workers packages
