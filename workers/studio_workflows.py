"""StudioJobWorkflow: one short workflow per GenerationJob (concepts, storyboard or refine).

Deterministic code only — activities are referenced by name. Postgres owns project state, so
jumping back to an earlier storyboard is a DB operation, not workflow state.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from adgen_shared.temporal import (
        STUDIO_GENERATE_ACTIVITY,
        STUDIO_JOB_WORKFLOW,
        STUDIO_MARK_FINISHED_ACTIVITY,
        STUDIO_MARK_RUNNING_ACTIVITY,
        STUDIO_PERSIST_ACTIVITY,
        STUDIO_RESERVE_BUDGET_ACTIVITY,
        STUDIO_SETTLE_USAGE_ACTIVITY,
    )

    from workers.workflow_common import describe_failure as _describe

BOOKKEEPING = {
    "start_to_close_timeout": timedelta(seconds=30),
    "retry_policy": RetryPolicy(maximum_attempts=10, maximum_interval=timedelta(seconds=30)),
}
LLM_CALL = {
    "start_to_close_timeout": timedelta(minutes=3),
    "retry_policy": RetryPolicy(
        initial_interval=timedelta(seconds=2),
        backoff_coefficient=2.0,
        maximum_interval=timedelta(minutes=1),
        maximum_attempts=6,
    ),
}


@workflow.defn(name=STUDIO_JOB_WORKFLOW)
class StudioJobWorkflow:
    @workflow.run
    async def run(self, job_id: int) -> dict:
        await workflow.execute_activity(STUDIO_MARK_RUNNING_ACTIVITY, job_id, **BOOKKEEPING)
        try:
            await workflow.execute_activity(STUDIO_RESERVE_BUDGET_ACTIVITY, job_id, **BOOKKEEPING)
            generated = await workflow.execute_activity(
                STUDIO_GENERATE_ACTIVITY, job_id, **LLM_CALL
            )
            result = await workflow.execute_activity(
                STUDIO_PERSIST_ACTIVITY, args=[job_id, generated], **BOOKKEEPING
            )
            usage = {k: generated[k] for k in ("provider", "model", "prompt_version", "usage")}
            await workflow.execute_activity(
                STUDIO_SETTLE_USAGE_ACTIVITY, args=[job_id, usage], **BOOKKEEPING
            )
        except ActivityError as err:
            code, message, details = _describe(err)
            if details.get("usage"):  # tokens spent before failing are still billable
                await workflow.execute_activity(
                    STUDIO_SETTLE_USAGE_ACTIVITY, args=[job_id, details], **BOOKKEEPING
                )
            await workflow.execute_activity(
                STUDIO_MARK_FINISHED_ACTIVITY,
                args=[job_id, "failed", code, message, None],
                **BOOKKEEPING,
            )
            return {"status": "failed", "error_code": code}

        await workflow.execute_activity(
            STUDIO_MARK_FINISHED_ACTIVITY, args=[job_id, "succeeded", "", "", result], **BOOKKEEPING
        )
        return {"status": "succeeded", "result": result}
