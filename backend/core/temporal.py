"""One Temporal client per process, reused for every start/signal/query.

Django has no ASGI lifespan hook, so the client is created lazily on first use. Clients are
cached per event loop: under ASGI that is a single client per process; sync code wrapped by
async_to_sync (tests, management commands) gets its own loop and therefore its own client.
"""

import asyncio
import weakref

from django.conf import settings
from temporalio.client import Client

_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Client]" = (
    weakref.WeakKeyDictionary()
)
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


async def get_temporal_client() -> Client:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is not None:
        return client
    lock = _locks.setdefault(loop, asyncio.Lock())
    async with lock:
        client = _clients.get(loop)
        if client is None:
            client = await Client.connect(
                settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE
            )
            _clients[loop] = client
    return client
