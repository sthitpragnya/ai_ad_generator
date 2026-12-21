"""Activities. ORM access happens ONLY here (never in workflow code). Sync activities run on the
worker's ThreadPoolExecutor after django.setup()."""

from adgen_shared.temporal import PING_DB_ACTIVITY
from django.db import close_old_connections, connection
from temporalio import activity


@activity.defn(name=PING_DB_ACTIVITY)
def ping_db() -> str:
    close_old_connections()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return "ok"
    finally:
        close_old_connections()
