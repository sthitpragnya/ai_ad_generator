"""RabbitMQ `domain` exchange → Channels groups. Run with `manage.py run_event_relay`.

Workers publish `studio.*` events to RabbitMQ (durable bus, architecture §6); this relay forwards
them to the `project.<id>` group so connected browsers refetch. Messages expire after a minute in
the relay queue: a late progress hint is worthless, and the UI refetches on reconnect anyway.
"""

import asyncio
import json
import logging

import aio_pika
from channels.layers import get_channel_layer
from django.conf import settings

from studio.consumers import project_group

log = logging.getLogger(__name__)
ROUTING_KEY = "studio.#"
EVENT_TYPES = {"studio.job.updated": "job.updated"}


async def relay_message(body: bytes, routing_key: str = "studio.job.updated") -> bool:
    try:
        payload = json.loads(body)
        project_id = int(payload["project_id"])
        event_type = EVENT_TYPES[routing_key]
    except (ValueError, KeyError, TypeError):
        log.warning("Dropping malformed relay message (%s): %r", routing_key, body[:200])
        return False
    await get_channel_layer().group_send(
        project_group(project_id), {"type": event_type, "payload": payload}
    )
    return True


async def run_relay(
    *,
    stop: asyncio.Event,
    ready: asyncio.Event | None = None,
    queue_name: str | None = None,
) -> None:
    connection = await aio_pika.connect_robust(settings.AMQP_URL)
    async with connection:
        channel = await connection.channel()
        await channel.set_qos(prefetch_count=50)
        exchange = await channel.declare_exchange(
            settings.DOMAIN_EVENTS_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
        )
        queue = await channel.declare_queue(
            queue_name or settings.WS_RELAY_QUEUE,
            durable=True,
            arguments={"x-message-ttl": 60_000},
        )
        await queue.bind(exchange, routing_key=ROUTING_KEY)

        async def on_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
            async with message.process(requeue=False):
                await relay_message(message.body, message.routing_key or "")

        tag = await queue.consume(on_message)
        log.info("Relaying %s from %s to Channels", ROUTING_KEY, settings.DOMAIN_EVENTS_EXCHANGE)
        if ready:
            ready.set()
        await stop.wait()
        await queue.cancel(tag)
