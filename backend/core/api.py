import asyncio
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from adgen_shared.temporal import HEALTH_CHECK_WORKFLOW
from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.http import JsonResponse
from ninja import Router

from assets import storage
from core.events import publish_event
from core.temporal import get_temporal_client

router = Router(tags=["system"])
CHECK_TIMEOUT_S = 5


def _db() -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return "ok"
    finally:
        close_old_connections()  # runs in a sync_to_async thread; don't leak the connection


def _redis() -> str:
    key = f"health:{uuid.uuid4()}"
    cache.set(key, "1", 5)
    if cache.get(key) != "1":
        raise RuntimeError("cache round-trip failed")
    return "ok"


def _storage() -> str:
    if not storage.container_exists():
        raise RuntimeError("asset container missing (run init_storage)")
    return "ok"


async def _rabbitmq() -> str:
    await publish_event("system.health", {"source": "api"})
    return "ok"


async def _temporal() -> str:
    client = await get_temporal_client()
    await client.service_client.check_health()
    return "ok"


async def _workflow() -> str:
    client = await get_temporal_client()
    result = await client.execute_workflow(
        HEALTH_CHECK_WORKFLOW,
        id=f"health-{uuid.uuid4()}",
        task_queue=settings.TEMPORAL_SYSTEM_TASK_QUEUE,
        execution_timeout=timedelta(seconds=15),
    )
    return f"db: {result['db']}"


async def _run(check: Callable[[], Awaitable[str]], timeout: float) -> dict:
    try:
        return {"ok": True, "detail": await asyncio.wait_for(check(), timeout)}
    except Exception as exc:  # report, never raise: health must always answer
        # Class name only — no hostnames or credentials in a public endpoint.
        return {"ok": False, "detail": type(exc).__name__}


@router.get("/health", auth=None)
async def health(request, deep: bool = False):
    if deep:  # deep runs a workflow per call: staff only, so it can't be used to load the system
        user = await request.auser()
        if not (user.is_authenticated and user.is_staff):
            return JsonResponse(
                {"detail": "Deep health checks require a staff session."}, status=403
            )
    checks: dict[str, Callable[[], Awaitable[str]]] = {
        "database": sync_to_async(_db),
        "redis": sync_to_async(_redis),
        "storage": sync_to_async(_storage),
        "rabbitmq": _rabbitmq,
        "temporal": _temporal,
    }
    names = list(checks)
    results = await asyncio.gather(*(_run(checks[n], CHECK_TIMEOUT_S) for n in names))
    body = {"checks": dict(zip(names, results, strict=True))}
    if deep:
        body["checks"]["workflow"] = await _run(_workflow, 20)
    ok = all(c["ok"] for c in body["checks"].values())
    body["status"] = "ok" if ok else "degraded"
    return JsonResponse(body, status=200 if ok else 503)
