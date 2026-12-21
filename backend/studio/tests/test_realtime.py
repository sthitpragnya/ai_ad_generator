"""Project WebSocket (Channels) and the RabbitMQ → Channels relay, through the real ASGI app."""

import asyncio
import json

import pytest
from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator
from django.test import Client

from config.asgi import application

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.integration]

ORIGIN = b"http://localhost:5173"


@pytest.fixture(autouse=True)
async def _close_async_orm_connections():
    yield
    from django.db import connections

    await sync_to_async(connections.close_all)()


@sync_to_async
def session_for(email, *, with_project=True):
    from accounts.models import AllowedEmail
    from accounts.services import register_user
    from projects.services import create_project

    AllowedEmail.objects.get_or_create(email=email)
    user = register_user(email=email, password="correct-horse-battery-9")
    project = None
    if with_project:
        project = create_project(workspace=user.workspace_memberships.get().workspace, name="P")
    client = Client()
    client.force_login(user)
    return client.cookies["sessionid"].value, project


async def assert_refused(ws):
    """Refusals accept then close with 4403 so browsers can see the code and stop retrying."""
    connected, _ = await ws.connect()
    assert connected
    message = await ws.receive_output(timeout=3)
    assert message == {"type": "websocket.close", "code": 4403}


def socket(project_id, session=None, origin=ORIGIN):
    headers = [(b"origin", origin)] if origin else []
    if session:
        headers.append((b"cookie", f"sessionid={session}".encode()))
    return WebsocketCommunicator(application, f"/ws/projects/{project_id}/", headers=headers)


async def test_the_owner_connects_and_receives_project_events():
    session, project = await session_for("a@test.dev")
    ws = socket(project.pk, session)

    connected, _ = await ws.connect()
    assert connected
    await get_channel_layer().group_send(
        f"project.{project.pk}",
        {"type": "job.updated", "payload": {"job_id": 1, "status": "running"}},
    )

    assert await ws.receive_json_from(timeout=3) == {
        "type": "job.updated",
        "job_id": 1,
        "status": "running",
    }
    await ws.disconnect()


async def test_anonymous_sockets_are_refused():
    _, project = await session_for("a@test.dev")

    await assert_refused(socket(project.pk))


async def test_another_workspaces_project_is_refused():
    _, project = await session_for("a@test.dev")
    bob_session, _ = await session_for("b@test.dev", with_project=False)

    await assert_refused(socket(project.pk, bob_session))


async def test_a_user_removed_from_the_allowlist_is_refused():
    from accounts.models import AllowedEmail

    session, project = await session_for("a@test.dev")
    await AllowedEmail.objects.filter(email="a@test.dev").aupdate(is_active=False)

    await assert_refused(socket(project.pk, session))


async def test_a_foreign_origin_is_refused():
    session, project = await session_for("a@test.dev")

    connected, _ = await socket(project.pk, session, origin=b"https://evil.example").connect()

    assert not connected


async def test_relay_forwards_studio_events_from_rabbitmq_to_the_project_socket():
    from core.events import publish_event
    from studio.relay import run_relay

    session, project = await session_for("a@test.dev")
    ws = socket(project.pk, session)
    assert (await ws.connect())[0]
    ready, stop = asyncio.Event(), asyncio.Event()
    relay = asyncio.create_task(run_relay(stop=stop, ready=ready, queue_name="ws-relay-test"))
    try:
        await asyncio.wait_for(ready.wait(), timeout=10)
        await publish_event(
            "studio.job.updated",
            {"project_id": project.pk, "job_id": 7, "status": "succeeded", "kind": "concepts"},
        )
        await publish_event("generation.usage", {"project_id": project.pk})  # not relayed

        message = await ws.receive_json_from(timeout=5)
        assert message["type"] == "job.updated" and message["job_id"] == 7
        assert await ws.receive_nothing(timeout=0.5)
    finally:
        stop.set()
        await asyncio.wait_for(relay, timeout=10)
        await ws.disconnect()


async def test_relay_drops_malformed_messages_without_crashing():
    from studio.relay import relay_message

    assert await relay_message(b"not json") is False
    assert await relay_message(json.dumps({"no_project": 1}).encode()) is False
