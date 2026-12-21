"""Domain events on RabbitMQ (durable topic exchange). Consumers: notifications, analytics and,
later, the credits ledger (`generation.usage`). Not used for work dispatch — that is Temporal's
job. M1 opens a connection per publish; pool it when publish volume warrants."""

import json
from typing import Any

import aio_pika
from django.conf import settings


async def publish_event(name: str, payload: dict[str, Any]) -> None:
    connection = await aio_pika.connect(settings.AMQP_URL, timeout=5)
    async with connection:
        channel = await connection.channel(publisher_confirms=True)
        exchange = await channel.declare_exchange(
            settings.DOMAIN_EVENTS_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
        )
        await exchange.publish(
            aio_pika.Message(
                body=json.dumps(payload).encode(),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=name,
        )
