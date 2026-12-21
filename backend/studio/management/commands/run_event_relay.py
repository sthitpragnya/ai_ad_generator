import asyncio
import signal

from django.core.management.base import BaseCommand

from studio.relay import run_relay


class Command(BaseCommand):
    help = "Forward studio.* domain events from RabbitMQ to project WebSocket groups."

    def handle(self, *args, **options):
        async def main():
            stop = asyncio.Event()
            loop = asyncio.get_running_loop()
            for sig in (signal.SIGINT, signal.SIGTERM):
                loop.add_signal_handler(sig, stop.set)
            await run_relay(stop=stop)

        asyncio.run(main())
