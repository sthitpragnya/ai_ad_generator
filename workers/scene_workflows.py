"""KeyframeWorkflow and VideoWorkflow (M3): one short workflow per scene job.

Deterministic code only; activities are referenced by name. The video poll loop lives here (a
durable timer between short status checks), so a worker restart mid-generation loses nothing.
"""

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from adgen_shared.scenes import MAX_QC_RETRIES
    from adgen_shared.temporal import (
        JOB_PHASE_ACTIVITY,
        KEYFRAME_GENERATE_ACTIVITY,
        KEYFRAME_QC_ACTIVITY,
        KEYFRAME_WORKFLOW,
        RENDER_ASSEMBLE_ACTIVITY,
        RENDER_PREPARE_ACTIVITY,
        RENDER_WORKFLOW,
        STILL_RENDER_ACTIVITY,
        STILL_WORKFLOW,
        STUDIO_MARK_FINISHED_ACTIVITY,
        STUDIO_MARK_RUNNING_ACTIVITY,
        STUDIO_RESERVE_BUDGET_ACTIVITY,
        STUDIO_SETTLE_USAGE_ACTIVITY,
        TASK_QUEUE_TTS,
        TTS_LINE_ACTIVITY,
        VIDEO_QC_ACTIVITY,
        VIDEO_STATUS_ACTIVITY,
        VIDEO_STORE_ACTIVITY,
        VIDEO_SUBMIT_ACTIVITY,
        VIDEO_WORKFLOW,
    )

    from workers.workflow_common import describe_failure

QUICK = {
    "start_to_close_timeout": timedelta(seconds=30),
    "retry_policy": RetryPolicy(maximum_attempts=10, maximum_interval=timedelta(seconds=30)),
}
PROVIDER_CALL = {
    "start_to_close_timeout": timedelta(minutes=4),
    "retry_policy": RetryPolicy(
        initial_interval=timedelta(seconds=5),
        backoff_coefficient=2.0,
        maximum_interval=timedelta(minutes=1),
        maximum_attempts=5,
    ),
}
QC_CALL = {  # QC failures are recorded inside the activity; this only retries crashes/timeouts
    "start_to_close_timeout": timedelta(minutes=3),
    "retry_policy": RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=5)),
}
VIDEO_TIMEOUT = timedelta(minutes=30)


async def _phase(job_id: int, phase: str) -> None:
    await workflow.execute_activity(JOB_PHASE_ACTIVITY, args=[job_id, phase], **QUICK)


async def _finish(job_id: int, status: str, code: str = "", message: str = "", result=None):
    await workflow.execute_activity(
        STUDIO_MARK_FINISHED_ACTIVITY, args=[job_id, status, code, message, result], **QUICK
    )


async def _settle(job_id: int, info: dict) -> None:
    await workflow.execute_activity(STUDIO_SETTLE_USAGE_ACTIVITY, args=[job_id, info], **QUICK)


@workflow.defn(name=KEYFRAME_WORKFLOW)
class KeyframeWorkflow:
    """Generate (or refine) → QC → on QC failure regenerate with the QC notes, at most
    MAX_QC_RETRIES times; the last version is flagged if it still fails."""

    @workflow.run
    async def run(self, job_id: int) -> dict:
        await workflow.execute_activity(STUDIO_MARK_RUNNING_ACTIVITY, job_id, **QUICK)
        images, qc_tokens, provider, model = 0, [0, 0], "", ""
        last = None
        try:
            await workflow.execute_activity(STUDIO_RESERVE_BUDGET_ACTIVITY, job_id, **QUICK)
            feedback = ""
            for attempt in range(MAX_QC_RETRIES + 1):
                await _phase(job_id, "generating" if attempt == 0 else f"retrying ({attempt})")
                last = await workflow.execute_activity(
                    KEYFRAME_GENERATE_ACTIVITY, args=[job_id, attempt, feedback], **PROVIDER_CALL
                )
                images += 1
                provider = last.get("provider", provider)
                model = last.get("model", model)
                await _phase(job_id, "checking")
                qc = await workflow.execute_activity(
                    KEYFRAME_QC_ACTIVITY, args=[job_id, last["keyframe_id"], attempt], **QC_CALL
                )
                usage = qc.get("usage") or {}
                qc_tokens[0] += usage.get("prompt_tokens", 0)
                qc_tokens[1] += usage.get("completion_tokens", 0)
                if qc.get("passes") is not False:
                    break
                feedback = "; ".join(i["detail"] for i in qc.get("issues", [])) or qc["summary"]
        except ActivityError as err:
            code, message, details = describe_failure(err)
            if images:
                await _settle(job_id, self._usage(images, qc_tokens, provider, model))
            await _finish(job_id, "failed", code, message)
            return {"status": "failed", "error_code": code}

        await _settle(job_id, self._usage(images, qc_tokens, provider, model))
        result = {"keyframe_version": last["version"]}
        await _finish(job_id, "succeeded", result=result)
        return {"status": "succeeded", "result": result}

    @staticmethod
    def _usage(images, qc_tokens, provider, model) -> dict:
        return {
            "provider": provider,
            "model": model,
            "prompt_version": "keyframe_v1",
            "usage": {
                "images": images,
                "qc_prompt_tokens": qc_tokens[0],
                "qc_completion_tokens": qc_tokens[1],
            },
            "cost_basis": "price_table",  # settle_usage prices images from settings
        }


@workflow.defn(name=VIDEO_WORKFLOW)
class VideoWorkflow:
    """Submit once → poll on a durable timer → store the clip → QC (flag only) → settle the
    provider-reported cost."""

    @workflow.run
    async def run(self, job_id: int, poll_seconds: float = 10.0) -> dict:
        await workflow.execute_activity(STUDIO_MARK_RUNNING_ACTIVITY, job_id, **QUICK)
        try:
            await workflow.execute_activity(STUDIO_RESERVE_BUDGET_ACTIVITY, job_id, **QUICK)
            await _phase(job_id, "submitting")
            await workflow.execute_activity(VIDEO_SUBMIT_ACTIVITY, job_id, **PROVIDER_CALL)
            await _phase(job_id, "generating")
            deadline = workflow.now() + VIDEO_TIMEOUT
            while True:
                await asyncio.sleep(poll_seconds)
                status = await workflow.execute_activity(VIDEO_STATUS_ACTIVITY, job_id, **QUICK)
                if status["state"] in ("completed", "failed"):
                    break
                if workflow.now() >= deadline:
                    status = {
                        "state": "failed",
                        "cost_usd": None,
                        "error": "The video took longer than 30 minutes. Check the "
                        "OpenRouter activity page before generating it again.",
                    }
                    break
            if status["state"] == "failed":
                await _settle(job_id, self._cost(status.get("cost_usd") or 0))
                await _finish(job_id, "failed", "video_failed", status.get("error") or "")
                return {"status": "failed", "error_code": "video_failed"}

            await _phase(job_id, "downloading")
            stored = await workflow.execute_activity(
                VIDEO_STORE_ACTIVITY, args=[job_id, status.get("cost_usd")], **PROVIDER_CALL
            )
            await _phase(job_id, "checking")
            await workflow.execute_activity(
                VIDEO_QC_ACTIVITY, args=[job_id, stored["clip_id"]], **QC_CALL
            )
            await _settle(job_id, self._cost(status.get("cost_usd")))
        except ActivityError as err:
            code, message, _ = describe_failure(err)
            await _finish(job_id, "failed", code, message)
            return {"status": "failed", "error_code": code}

        result = {"clip_version": stored["version"]}
        await _finish(job_id, "succeeded", result=result)
        return {"status": "succeeded", "result": result}

    @staticmethod
    def _cost(cost_usd) -> dict:
        return {
            "provider": "",
            "model": "",
            "prompt_version": "video_v1",
            "usage": {"provider_reported_cost": cost_usd},
            "cost_usd": cost_usd,
            "cost_basis": "provider_reported",
        }


@workflow.defn(name=STILL_WORKFLOW)
class StillWorkflow:
    """Still scenes: render the approved keyframe with a camera move (ffmpeg, no provider)."""

    @workflow.run
    async def run(self, job_id: int) -> dict:
        await workflow.execute_activity(STUDIO_MARK_RUNNING_ACTIVITY, job_id, **QUICK)
        try:
            await _phase(job_id, "rendering")
            stored = await workflow.execute_activity(STILL_RENDER_ACTIVITY, job_id, **PROVIDER_CALL)
            await _settle(
                job_id,
                {
                    "prompt_version": "still_v1",
                    "usage": {"renders": 1},
                    "cost_usd": 0,
                    "cost_basis": "local",
                },
            )
        except ActivityError as err:
            code, message, _ = describe_failure(err)
            await _finish(job_id, "failed", code, message)
            return {"status": "failed", "error_code": code}
        result = {"clip_version": stored["version"]}
        await _finish(job_id, "succeeded", result=result)
        return {"status": "succeeded", "result": result}


ASSEMBLE_CALL = {
    "start_to_close_timeout": timedelta(minutes=20),
    "heartbeat_timeout": timedelta(minutes=1),
    "retry_policy": RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=10)),
}


@workflow.defn(name=RENDER_WORKFLOW)
class RenderWorkflow:
    """Final ad: synthesize the uncached voice lines in parallel (tts queue), then assemble."""

    @workflow.run
    async def run(self, job_id: int, tts_queue: str = TASK_QUEUE_TTS) -> dict:
        await workflow.execute_activity(STUDIO_MARK_RUNNING_ACTIVITY, job_id, **QUICK)
        try:
            await _phase(job_id, "voiceover")
            missing = await workflow.execute_activity(RENDER_PREPARE_ACTIVITY, job_id, **QUICK)
            spoken = await asyncio.gather(
                *(
                    workflow.execute_activity(
                        TTS_LINE_ACTIVITY,
                        args=[job_id, line["key"], line["text"]],
                        task_queue=tts_queue,
                        **PROVIDER_CALL,
                    )
                    for line in missing
                )
            )
            await _phase(job_id, "rendering")
            stored = await workflow.execute_activity(
                RENDER_ASSEMBLE_ACTIVITY, job_id, **ASSEMBLE_CALL
            )
            billed = [s for s in spoken if s["characters"]]
            await _settle(
                job_id,
                {
                    "provider": billed[0]["provider"] if billed else "",
                    "model": billed[0]["model"] if billed else "",
                    "prompt_version": "render_v1",
                    "usage": {"characters": sum(s["characters"] for s in spoken)},
                    "cost_basis": "price_table",
                },
            )
        except ActivityError as err:
            code, message, _ = describe_failure(err)
            await _finish(job_id, "failed", code, message)
            return {"status": "failed", "error_code": code}
        result = {"render_version": stored["version"]}
        await _finish(job_id, "succeeded", result=result)
        return {"status": "succeeded", "result": result}
