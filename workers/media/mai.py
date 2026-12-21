"""MAI image models on Azure AI Foundry (MAI-Image-2.6).

- generations: POST {resource}/mai/v1/images/generations, JSON {model, prompt, width, height}
- edits:       POST {resource}/mai/v1/images/edits, multipart, up to 5 `image` parts
Both return {"data": [{"b64_json": <PNG>}]}. Auth: `api-key` header. Outputs are normalised to
the requested size because edits pick their own aspect ratio.
"""

import base64

import httpx2
from adgen_shared.providers import azure_model_from_env

from workers.llm.azure import resource_root
from workers.llm.base import ProviderRejected
from workers.media import frames
from workers.media.base import ImageResult, ProviderBusy

MAX_REFERENCES = 5


class MaiImage:
    name = "azure_mai"

    def __init__(self, *, endpoint: str, api_key: str, deployment: str, http_client=None):
        if not (endpoint and api_key and deployment):
            raise ProviderRejected(
                "Azure endpoint, key and AZURE_OPENAI_DEPLOYMENT_IMAGE must be set"
            )
        self.model = deployment
        self._root = resource_root(endpoint)
        self._headers = {"api-key": api_key}
        self._http = http_client or httpx2.Client(timeout=180)

    @classmethod
    def from_env(cls) -> "MaiImage":
        cfg = azure_model_from_env("image")
        return cls(endpoint=cfg.endpoint, api_key=cfg.api_key, deployment=cfg.deployment)

    def generate(self, *, prompt: str, width: int, height: int) -> ImageResult:
        body = {"model": self.model, "prompt": prompt, "width": width, "height": height}
        response = self._post("generations", json=body)
        return self._result(response, width, height)

    def edit(self, *, prompt: str, images: list[bytes], width: int, height: int) -> ImageResult:
        if not 1 <= len(images) <= MAX_REFERENCES:
            raise ProviderRejected(f"Image edits take 1–{MAX_REFERENCES} reference images")
        files = [("image", (f"ref{i}.png", data, "image/png")) for i, data in enumerate(images)]
        response = self._post("edits", data={"model": self.model, "prompt": prompt}, files=files)
        return self._result(response, width, height)

    def _post(self, op: str, **kwargs) -> httpx2.Response:
        try:
            response = self._http.post(
                f"{self._root}/mai/v1/images/{op}", headers=self._headers, **kwargs
            )
        except httpx2.TransportError as exc:
            raise ProviderBusy(f"Azure image service unreachable: {exc}") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderBusy(f"Azure image service busy ({response.status_code})")
        if response.status_code >= 400:
            raise ProviderRejected(_message(response, "The image service rejected the request"))
        return response

    def _result(self, response: httpx2.Response, width: int, height: int) -> ImageResult:
        try:
            raw = base64.b64decode(response.json()["data"][0]["b64_json"])
        except (KeyError, IndexError, ValueError) as exc:
            raise ProviderRejected("The image service returned no image") from exc
        return ImageResult(frames.fit_png(raw, width, height), self.name, self.model)


def _message(response: httpx2.Response, fallback: str) -> str:
    try:
        error = response.json().get("error", {})
        detail = error.get("message") if isinstance(error, dict) else str(error)
    except ValueError:
        detail = response.text[:300]
    return f"{fallback} ({response.status_code}): {detail or 'no details'}"
