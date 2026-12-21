"""HealthCheckWorkflow end to end on the compose Temporal server with an in-process worker."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from adgen_shared.temporal import HEALTH_CHECK_WORKFLOW
from django.conf import settings
from temporalio.client import Client
from temporalio.worker import Worker

from workers.activities import ping_db
from workers.workflows import HealthCheckWorkflow

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.integration]


async def test_health_check_workflow_pings_the_database_via_an_activity():
    client = await Client.connect(settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE)
    queue = f"test-{uuid.uuid4()}"

    async with Worker(
        client,
        task_queue=queue,
        workflows=[HealthCheckWorkflow],
        activities=[ping_db],
        activity_executor=ThreadPoolExecutor(max_workers=2),
    ):
        result = await client.execute_workflow(
            HEALTH_CHECK_WORKFLOW, id=f"test-health-{uuid.uuid4()}", task_queue=queue
        )

    assert result == {"db": "ok"}
