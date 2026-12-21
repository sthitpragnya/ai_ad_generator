"""Deterministic helpers shared by the workflow modules (no I/O, no Django)."""

from temporalio.exceptions import ActivityError, ApplicationError

# Error codes the activities raise deliberately; anything else is reported generically.
KNOWN_CODES = {
    "content_filtered",
    "invalid_output",
    "provider_rejected",
    "llm_error",
    "submit_uncertain",
}
UNAVAILABLE = (
    "provider_unavailable",
    "The AI provider is busy or unreachable right now. Please try again in a few minutes.",
)


def describe_failure(err: ActivityError) -> tuple[str, str, dict]:
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.type in KNOWN_CODES:
        details = cause.details[0] if cause.details else {}
        return cause.type, cause.message, details if isinstance(details, dict) else {}
    return UNAVAILABLE[0], UNAVAILABLE[1], {}
