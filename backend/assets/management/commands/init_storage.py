from django.core.management.base import BaseCommand

from assets import storage


class Command(BaseCommand):
    help = "Create the asset container and set Blob service CORS (idempotent)."

    def handle(self, *args, **options):
        storage.ensure_container()
        self.stdout.write(self.style.SUCCESS("Storage container and CORS are configured."))
