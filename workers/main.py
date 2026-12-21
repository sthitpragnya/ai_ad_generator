"""Temporal worker entrypoint: `uv run python -m workers.main` (or `make worker`)."""

import asyncio
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from adgen_shared.temporal import (  # noqa: E402
    TASK_QUEUE_IMAGE,
    TASK_QUEUE_LLM,
    TASK_QUEUE_RENDER,
    TASK_QUEUE_SYSTEM,
    TASK_QUEUE_TTS,
    TASK_QUEUE_VIDEO,
)
from django.conf import settings  # noqa: E402
from temporalio.client import Client  # noqa: E402
from temporalio.worker import Worker  # noqa: E402

from workers.activities import ping_db  # noqa: E402
from workers.render_activities import ALL_RENDER_ACTIVITIES  # noqa: E402
from workers.scene_activities import ALL_SCENE_ACTIVITIES  # noqa: E402
from workers.scene_workflows import (  # noqa: E402
    KeyframeWorkflow,
    RenderWorkflow,
    StillWorkflow,
    VideoWorkflow,
)
from workers.studio_activities import ALL_ACTIVITIES as STUDIO_ACTIVITIES  # noqa: E402
from workers.studio_workflows import StudioJobWorkflow  # noqa: E402
from workers.workflows import HealthCheckWorkflow  # noqa: E402

log = logging.getLogger("workers")


async def main() -> None:
    client = await Client.connect(settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE)
    with ThreadPoolExecutor(max_workers=int(os.environ.get("WORKER_THREADS", "8"))) as executor:
        workers = [
            Worker(
                client,
                task_queue=TASK_QUEUE_SYSTEM,
                workflows=[HealthCheckWorkflow],
                activities=[ping_db],
                activity_executor=executor,
            ),
            # LLM steps: concurrency capped so one demo can't exhaust the deployment's TPM quota.
            Worker(
                client,
                task_queue=TASK_QUEUE_LLM,
                workflows=[StudioJobWorkflow],
                activities=STUDIO_ACTIVITIES,
                activity_executor=executor,
                max_concurrent_activities=int(os.environ.get("LLM_MAX_CONCURRENCY", "4")),
            ),
            # Keyframes: MAI-Image-2.6 allows ~6 requests/min at tier 1.
            Worker(
                client,
                task_queue=TASK_QUEUE_IMAGE,
                workflows=[KeyframeWorkflow],
                activities=[*STUDIO_ACTIVITIES, *ALL_SCENE_ACTIVITIES],
                activity_executor=executor,
                max_concurrent_activities=int(os.environ.get("IMAGE_MAX_CONCURRENCY", "2")),
            ),
            Worker(
                client,
                task_queue=TASK_QUEUE_VIDEO,
                workflows=[VideoWorkflow],
                activities=[*STUDIO_ACTIVITIES, *ALL_SCENE_ACTIVITIES],
                activity_executor=executor,
                max_concurrent_activities=int(os.environ.get("VIDEO_MAX_CONCURRENCY", "3")),
            ),
            # Voiceover lines (gpt-4o-mini-tts).
            Worker(
                client,
                task_queue=TASK_QUEUE_TTS,
                activities=ALL_RENDER_ACTIVITIES,
                activity_executor=executor,
                max_concurrent_activities=int(os.environ.get("TTS_MAX_CONCURRENCY", "2")),
            ),
            # ffmpeg renders (stills and the final ad): CPU-bound, keep it small.
            Worker(
                client,
                task_queue=TASK_QUEUE_RENDER,
                workflows=[StillWorkflow, RenderWorkflow],
                activities=[*STUDIO_ACTIVITIES, *ALL_SCENE_ACTIVITIES, *ALL_RENDER_ACTIVITIES],
                activity_executor=executor,
                max_concurrent_activities=int(os.environ.get("RENDER_MAX_CONCURRENCY", "2")),
            ),
        ]
        log.info(
            "Workers on %s at %s (LLM_PROVIDER=%s, MEDIA_PROVIDER=%s)",
            [
                TASK_QUEUE_SYSTEM,
                TASK_QUEUE_LLM,
                TASK_QUEUE_IMAGE,
                TASK_QUEUE_VIDEO,
                TASK_QUEUE_TTS,
                TASK_QUEUE_RENDER,
            ],
            settings.TEMPORAL_ADDRESS,
            os.environ.get("LLM_PROVIDER", "fake"),
            os.environ.get("MEDIA_PROVIDER", "fake"),
        )
        await asyncio.gather(*(w.run() for w in workers))


if __name__ == "__main__":
    asyncio.run(main())
