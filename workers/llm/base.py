"""Provider-neutral LLM types, error classes and the validate-and-repair helper.

Errors here are plain exceptions; activities translate them into Temporal ApplicationErrors.
Anything that is not an `LLMError` (429, 5xx, timeouts) is left to propagate so Temporal retries it.
"""

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)  # kept for Protocol/adapters that annotate with it

DATA_OPEN, DATA_CLOSE = "<project_data>", "</project_data>"


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
        )


@dataclass(frozen=True)
class LLMResult[D]:
    output: D
    usage: Usage
    provider: str
    model: str


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_structured(self, *, system: str, user: str, schema: type[T]) -> LLMResult[T]: ...


class LLMError(Exception):
    """Non-retryable provider outcome. `usage` is what was spent before failing (still billable)."""

    code = "llm_error"

    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage or Usage()


class ContentFiltered(LLMError):
    code = "content_filtered"


class InvalidOutput(LLMError):
    code = "invalid_output"


class ProviderRejected(LLMError):
    """Auth, missing deployment, bad request: retrying will not help."""

    code = "provider_rejected"


def complete_validated[S: BaseModel, D](
    llm: LLMProvider,
    *,
    system: str,
    user: str,
    schema: type[S],
    validate: Callable[[S], D],
    images: list[bytes] | None = None,
) -> LLMResult[D]:
    """Call the model, validate into a domain object; on failure retry once with the error."""
    usage = Usage()
    prompt = user
    last_error = ""
    for _attempt in range(2):
        try:
            extra = {"images": images} if images else {}
            result = llm.complete_structured(system=system, user=prompt, schema=schema, **extra)
        except LLMError as exc:
            exc.usage = usage + exc.usage
            raise
        usage = usage + result.usage
        try:
            return LLMResult(validate(result.output), usage, result.provider, result.model)
        except (ValidationError, ValueError) as exc:
            last_error = str(exc)
            prompt = (
                f"{user}\n\nYour previous answer did not pass validation:\n{last_error}\n"
                "Return a corrected answer that satisfies every rule."
            )
    raise InvalidOutput(f"Model output failed validation twice: {last_error}", usage)


def project_data_block(data: dict) -> str:
    """JSON with '<' escaped so creator text can never close the data block early."""
    body = json.dumps(data, ensure_ascii=False, indent=1).replace("<", "\\u003c")
    return f"{DATA_OPEN}\n{body}\n{DATA_CLOSE}"


def extract_project_data(user: str) -> dict:
    start = user.index(DATA_OPEN) + len(DATA_OPEN)
    end = user.index(DATA_CLOSE, start)
    return json.loads(user[start:end])


def get_llm_provider() -> LLMProvider:
    """`LLM_PROVIDER=azure|fake` (default fake, so dev and tests never spend by accident)."""
    kind = os.environ.get("LLM_PROVIDER", "fake").lower()
    if kind == "azure":
        from workers.llm.azure import AzureOpenAILLM

        return AzureOpenAILLM.from_env()
    if kind == "fake":
        from workers.llm.fake import FakeLLM

        return FakeLLM()
    raise ValueError(f"Unknown LLM_PROVIDER {kind!r}")
