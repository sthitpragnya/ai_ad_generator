"""Azure AI Foundry chat adapter using strict structured outputs.

Uses Foundry's OpenAI-compatible v1 route (`<resource>/openai/v1/chat/completions`, deployment
name passed as `model`, no api-version). It serves Azure OpenAI models and other Foundry models
(e.g. DeepSeek) alike, unlike the legacy `/openai/deployments/<name>` route.

The SDK's own retries are disabled: Temporal owns retry/backoff, so a 429 surfaces once per
activity attempt instead of being multiplied inside it.
"""

import base64
from urllib.parse import urlsplit

import openai
from adgen_shared.providers import azure_model_from_env

from workers.llm.base import (
    ContentFiltered,
    InvalidOutput,
    LLMResult,
    ProviderRejected,
    T,
    Usage,
)

RETRYABLE_STATUS = {408, 409, 429}


def resource_root(endpoint: str) -> str:
    """`https://<resource>.services.ai.azure.com` from any portal URL variant (path ignored)."""
    parts = urlsplit(endpoint.strip())
    if not (parts.scheme and parts.netloc):
        raise ProviderRejected(f"AZURE_OPENAI_ENDPOINT is not a URL: {endpoint!r}")
    return f"{parts.scheme}://{parts.netloc}"


def v1_base_url(endpoint: str) -> str:
    """Accept the resource URL with or without a path (portal pages show several variants)."""
    return f"{resource_root(endpoint)}/openai/v1/"


class AzureOpenAILLM:
    name = "azure_openai"

    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        deployment: str,
        timeout: float = 90.0,
        http_client=None,
    ):
        if not (endpoint and api_key and deployment):
            raise ProviderRejected("Azure OpenAI endpoint, key and LLM deployment must be set")
        self.model = deployment
        self._deployment = deployment
        self._client = openai.OpenAI(
            base_url=v1_base_url(endpoint),
            api_key=api_key,
            default_headers={"api-key": api_key},  # Azure's key header; Bearer is sent too
            timeout=timeout,
            max_retries=0,
            http_client=http_client,
        )

    @classmethod
    def vision_from_env(cls) -> "AzureOpenAILLM":
        """The image-capable deployment used for QC (AZURE_OPENAI_DEPLOYMENT_VISION)."""
        cfg = azure_model_from_env("vision")
        return cls(endpoint=cfg.endpoint, api_key=cfg.api_key, deployment=cfg.deployment)

    @classmethod
    def from_env(cls) -> "AzureOpenAILLM":
        cfg = azure_model_from_env("llm")
        return cls(endpoint=cfg.endpoint, api_key=cfg.api_key, deployment=cfg.deployment)

    def complete_structured(
        self, *, system: str, user: str, schema: type[T], images: list[bytes] | None = None
    ) -> LLMResult[T]:
        content = user
        if images:  # vision: text first, then each image as a data-URL part (JPEG expected)
            content = [{"type": "text", "text": user}] + [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(i).decode()},
                }
                for i in images
            ]
        try:
            response = self._client.chat.completions.parse(
                model=self._deployment,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": content},
                ],
                response_format=schema,
            )
        except openai.ContentFilterFinishReasonError as exc:
            raise ContentFiltered("The model's answer was blocked by the content filter") from exc
        except openai.LengthFinishReasonError as exc:
            raise InvalidOutput("The model's answer was cut off (token limit)") from exc
        except openai.APIStatusError as exc:
            if exc.status_code == 400 and getattr(exc, "code", None) == "content_filter":
                raise ContentFiltered("The request was blocked by the content filter") from exc
            if exc.status_code < 500 and exc.status_code not in RETRYABLE_STATUS:
                raise ProviderRejected(
                    f"Azure OpenAI rejected the request ({exc.status_code})"
                ) from exc
            raise  # 429 / 5xx: let Temporal retry with backoff

        choice = response.choices[0]
        usage = Usage(
            prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
            completion_tokens=response.usage.completion_tokens if response.usage else 0,
        )
        if choice.finish_reason == "content_filter":
            raise ContentFiltered("The model's answer was blocked by the content filter", usage)
        if choice.message.refusal:
            raise ContentFiltered(f"The model refused: {choice.message.refusal}", usage)
        if choice.message.parsed is None:
            raise InvalidOutput("The model returned no structured output", usage)
        return LLMResult(choice.message.parsed, usage, self.name, response.model or self.model)
