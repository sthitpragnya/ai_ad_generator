"""Workflow definitions. Deterministic code only: no ORM, no I/O, no Django imports — activities
are referenced by name so this module stays sandbox-safe."""

from datetime import timedelta

from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from adgen_shared.temporal import HEALTH_CHECK_WORKFLOW, PING_DB_ACTIVITY


@workflow.defn(name=HEALTH_CHECK_WORKFLOW)
class HealthCheckWorkflow:
    @workflow.run
    async def run(self) -> dict[str, str]:
        # Versioning example for future changes:
        #   if workflow.patched("health-v2"): ... new behaviour ...
        #   else: ... old behaviour ...
        db = await workflow.execute_activity(
            PING_DB_ACTIVITY, start_to_close_timeout=timedelta(seconds=10)
        )
        return {"db": db}
