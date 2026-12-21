"""StudioJobWorkflow end to end on the compose Temporal server with an in-process worker and the
fake LLM. Jobs are created through the real service layer (without starting a workflow)."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from adgen_shared.temporal import STUDIO_JOB_WORKFLOW
from asgiref.sync import sync_to_async
from django.conf import settings
from temporalio.api.enums.v1 import EventType
from temporalio.client import Client
from temporalio.worker import Worker

from workers import studio_activities
from workers.llm.base import LLMResult, Usage
from workers.studio_activities import ALL_ACTIVITIES
from workers.studio_workflows import StudioJobWorkflow

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.integration]

BRIEF = {"objective": "Launch the zero-sugar summer flavour", "duration_seconds": 30}


@pytest.fixture(autouse=True)
async def _close_async_orm_connections():
    """sync_to_async/async ORM calls run on asgiref's worker thread; close its DB connection so
    the test database can be dropped at teardown."""
    yield
    from django.db import connections

    await sync_to_async(connections.close_all)()


@pytest.fixture(autouse=True)
def _no_events(monkeypatch):
    """Record domain events instead of hitting RabbitMQ (the relay has its own integration test)."""
    sent = []
    monkeypatch.setattr(
        studio_activities, "emit", lambda name, payload: sent.append((name, payload))
    )
    return sent


@sync_to_async
def make_project(email="a@test.dev"):
    from accounts.models import AllowedEmail
    from accounts.services import register_user
    from projects.services import create_project
    from studio.models import Brief

    AllowedEmail.objects.create(email=email)
    user = register_user(email=email, password="correct-horse-battery-9")
    project = create_project(workspace=user.workspace_memberships.get().workspace, name="P")
    Brief.objects.create(project=project, **BRIEF)
    return user, project


@sync_to_async
def enqueue(project, user, kind, **extra):
    from studio import services

    return services.create_job(project=project, user=user, kind=kind, **extra)


@sync_to_async
def reload(model, pk):
    return model.objects.get(pk=pk)


async def run(job, *, attempts=False):
    client = await Client.connect(settings.TEMPORAL_ADDRESS, namespace=settings.TEMPORAL_NAMESPACE)
    queue = f"test-{uuid.uuid4()}"
    async with Worker(
        client,
        task_queue=queue,
        workflows=[StudioJobWorkflow],
        activities=ALL_ACTIVITIES,
        activity_executor=ThreadPoolExecutor(max_workers=4),
    ):
        handle = await client.start_workflow(
            STUDIO_JOB_WORKFLOW, job.pk, id=f"test-studio-{uuid.uuid4()}", task_queue=queue
        )
        result = await handle.result()
        history = await handle.fetch_history()
    started = [
        e.activity_task_started_event_attributes.attempt
        for e in history.events
        if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED
    ]
    return (result, started) if attempts else result


async def test_concepts_job_creates_a_batch_records_usage_and_succeeds(_no_events):
    from studio.models import Concept, GenerationJob

    user, project = await make_project()
    job = await enqueue(project, user, "concepts")

    result = await run(job)

    job = await reload(GenerationJob, job.pk)
    assert result["status"] == "succeeded" and job.status == "succeeded"
    assert job.provider == "fake" and job.usage["prompt_tokens"] > 0
    assert job.prompt_version == "concepts_v1" and job.started_at and job.finished_at
    assert await Concept.objects.filter(job=job).acount() == 3
    names = [n for n, _ in _no_events]
    assert names.count("studio.job.updated") == 2  # running, succeeded
    assert "generation.usage" in names
    usage_event = next(p for n, p in _no_events if n == "generation.usage")
    assert usage_event["idempotency_key"] == f"studio-job-{job.pk}"


async def test_storyboard_job_creates_version_1_linked_to_the_concept():
    from studio.models import Concept, Storyboard

    user, project = await make_project()
    await run(await enqueue(project, user, "concepts"))
    concept = await Concept.objects.filter(project=project).afirst()

    job = await enqueue(project, user, "storyboard", concept=concept)
    await run(job)

    board = await Storyboard.objects.aget(project=project)
    assert board.version == 1 and board.source == "generated"
    assert board.concept_id == concept.pk and board.job_id == job.pk
    assert sum(s["duration_seconds"] for s in board.content["scenes"]) == 30


async def _storyboard(project, user):
    from studio.models import Concept, Storyboard

    await run(await enqueue(project, user, "concepts"))
    concept = await Concept.objects.filter(project=project).afirst()
    await run(await enqueue(project, user, "storyboard", concept=concept))
    return await Storyboard.objects.aget(project=project, version=1)


async def test_refine_job_creates_a_new_version_whose_parent_is_the_source():
    from studio.models import Storyboard

    user, project = await make_project()
    v1 = await _storyboard(project, user)
    target = v1.content["scenes"][1]["scene_id"]

    await run(
        await enqueue(
            project, user, "refine", storyboard=v1, instructions="Punchier", scene_ids=[target]
        )
    )

    v2 = await Storyboard.objects.select_related("parent").aget(project=project, version=2)
    assert v2.source == "refined" and v2.parent_id == v1.pk and v2.concept_id == v1.concept_id
    old, new = v1.content["scenes"], v2.content["scenes"]
    assert [s["scene_id"] for s in new] == [s["scene_id"] for s in old]
    assert new[0] == old[0] and new[1]["vo_line"] != old[1]["vo_line"]


async def test_a_scoped_refine_that_changes_other_scenes_fails_without_a_new_version(monkeypatch):
    from adgen_shared.studio import StoryboardDraft

    from studio.models import GenerationJob, Storyboard

    user, project = await make_project()
    v1 = await _storyboard(project, user)
    scenes = v1.content["scenes"]

    class Meddler:
        name, model = "meddler", "m-1"

        def complete_structured(self, *, system, user, schema):
            changed = [{**s, "vo_line": "rewritten everywhere"} for s in scenes]
            draft = StoryboardDraft.model_validate({"title": "t", "scenes": changed})
            return LLMResult(draft, Usage(5, 5), self.name, self.model)

    monkeypatch.setattr(studio_activities, "get_llm_provider", Meddler)
    job = await enqueue(
        project,
        user,
        "refine",
        storyboard=v1,
        instructions="Only scene 1",
        scene_ids=[scenes[0]["scene_id"]],
    )

    result = await run(job)

    job = await reload(GenerationJob, job.pk)
    assert result["status"] == "failed" and job.status == "failed"
    assert job.error_code == "invalid_output"
    assert job.usage == {"prompt_tokens": 10, "completion_tokens": 10}  # both attempts billed
    assert await Storyboard.objects.filter(project=project).acount() == 1


async def test_a_content_filter_rejection_fails_the_job_without_retrying():
    from studio.models import Brief, GenerationJob

    user, project = await make_project()
    await Brief.objects.filter(project=project).aupdate(objective="x [[content_filter]]")
    job = await enqueue(project, user, "concepts")

    result, attempts = await run(job, attempts=True)

    job = await reload(GenerationJob, job.pk)
    assert result["status"] == "failed" and job.error_code == "content_filtered"
    assert "content filter" in job.error_message.lower()
    assert max(attempts) == 1


async def test_persist_is_idempotent_when_an_activity_is_retried():
    from studio.models import Concept

    user, project = await make_project()
    job = await enqueue(project, user, "concepts")
    await run(job)

    result = await sync_to_async(studio_activities.studio_generate)(job.pk)
    await sync_to_async(studio_activities.studio_persist)(job.pk, result)

    assert await Concept.objects.filter(job_id=job.pk).acount() == 3


async def test_a_storyboard_with_cut_lengths_we_cannot_produce_is_repaired(monkeypatch):
    from adgen_shared.studio import StoryboardDraft

    from studio.models import Concept, GenerationJob, Storyboard

    user, project = await make_project()
    await run(await enqueue(project, user, "concepts"))
    concept = await Concept.objects.filter(project=project).afirst()

    def scene(seconds, mode="image_to_video", asset_id=None):
        return {
            "scene_id": None,
            "duration_seconds": seconds,
            "shot_prompt": "p",
            "camera": "",
            "vo_line": "",
            "on_screen_text": "",
            "generation_mode": mode,
            "asset_id": asset_id,
        }

    drafts = iter(
        [
            {"title": "t", "scenes": [scene(2.3), scene(3), scene(24.7)]},  # off-step and >15s cuts
            {"title": "t", "scenes": [scene(10), scene(10), scene(10)]},
        ]
    )
    prompts_seen = []

    class TooShort:
        name, model = "short", "s-1"

        def complete_structured(self, *, system, user, schema):
            prompts_seen.append(user)
            return LLMResult(
                StoryboardDraft.model_validate(next(drafts)), Usage(1, 1), self.name, self.model
            )

    monkeypatch.setattr(studio_activities, "get_llm_provider", TooShort)
    job = await enqueue(project, user, "storyboard", concept=concept)

    await run(job)

    job = await reload(GenerationJob, job.pk)
    assert job.status == "succeeded" and len(prompts_seen) == 2
    assert "half-second steps" in prompts_seen[1]
    board = await Storyboard.objects.aget(project=project)
    assert [s["duration_seconds"] for s in board.content["scenes"]] == [10, 10, 10]
