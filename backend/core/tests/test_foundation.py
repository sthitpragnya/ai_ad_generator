"""Health endpoint, Temporal client reuse and domain-event publishing — against the compose
services (Postgres, Redis, RabbitMQ, Temporal, Azurite)."""

import asyncio
import json
import uuid
from concurrent.futures import ThreadPoolExecutor

import aio_pika
import pytest
from django.conf import settings
from django.test import AsyncClient, override_settings

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def _storage_container(django_db_blocker):
    from assets import storage

    with django_db_blocker.unblock():
        storage.ensure_container()


# --- Temporal client ----------------------------------------------------------


async def test_temporal_client_is_created_once_and_reused():
    from core.temporal import get_temporal_client

    first, second = await asyncio.gather(get_temporal_client(), get_temporal_client())

    assert first is second
    assert first is await get_temporal_client()


# --- domain events ------------------------------------------------------------


async def test_publish_event_delivers_json_to_queues_bound_on_the_domain_exchange():
    from core.events import publish_event

    conn = await aio_pika.connect_robust(settings.AMQP_URL)
    async with conn:
        channel = await conn.channel()
        exchange = await channel.declare_exchange(
            settings.DOMAIN_EVENTS_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
        )
        queue = await channel.declare_queue(exclusive=True, auto_delete=True)
        await queue.bind(exchange, routing_key="test.#")

        await publish_event("test.ping", {"n": 1})

        message = await queue.get(timeout=5, fail=True)
        await message.ack()

    assert message.routing_key == "test.ping"
    assert json.loads(message.body) == {"n": 1}
    assert message.content_type == "application/json"
    assert message.delivery_mode == aio_pika.DeliveryMode.PERSISTENT


# --- health endpoint ----------------------------------------------------------


async def _staff_user():
    from asgiref.sync import sync_to_async
    from django.contrib.auth import get_user_model

    create = get_user_model().objects.create_user
    return await sync_to_async(create)(email=f"ops-{uuid.uuid4()}@test.dev", is_staff=True)


@pytest.mark.django_db(transaction=True)
async def test_health_reports_every_dependency_ok():
    resp = await AsyncClient().get("/api/v1/health")

    body = resp.json()
    assert resp.status_code == 200, body
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"database", "redis", "rabbitmq", "temporal", "storage"}
    assert all(check["ok"] for check in body["checks"].values())


@pytest.mark.django_db(transaction=True)
async def test_health_is_503_and_names_the_failing_dependency():
    with override_settings(AMQP_URL="amqp://adgen:adgen@localhost:1/"):
        resp = await AsyncClient().get("/api/v1/health")

    body = resp.json()
    assert resp.status_code == 503
    assert body["status"] == "degraded"
    assert body["checks"]["rabbitmq"]["ok"] is False
    assert body["checks"]["database"]["ok"] is True


@pytest.mark.django_db(transaction=True)
async def test_deep_health_is_refused_for_anonymous_callers():
    resp = await AsyncClient().get("/api/v1/health?deep=1")

    assert resp.status_code == 403


@pytest.mark.django_db(transaction=True)
async def test_deep_health_runs_the_health_check_workflow_on_a_worker():
    from temporalio.worker import Worker

    from core.temporal import get_temporal_client
    from workers.activities import ping_db
    from workers.workflows import HealthCheckWorkflow

    queue = f"test-{uuid.uuid4()}"
    client = await get_temporal_client()
    with override_settings(TEMPORAL_SYSTEM_TASK_QUEUE=queue):
        async with Worker(
            client,
            task_queue=queue,
            workflows=[HealthCheckWorkflow],
            activities=[ping_db],
            activity_executor=ThreadPoolExecutor(max_workers=2),
        ):
            staff = AsyncClient()
            await staff.aforce_login(await _staff_user())
            resp = await staff.get("/api/v1/health?deep=1")

    body = resp.json()
    assert resp.status_code == 200, body
    assert body["checks"]["workflow"] == {"ok": True, "detail": "db: ok"}
