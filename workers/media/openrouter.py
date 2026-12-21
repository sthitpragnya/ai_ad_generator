"""OpenRouter Video API (video generation only; model from OPENROUTER_VIDEO_MODEL).

Job-based: POST /videos → 202 {id}; GET /videos/{id} until completed|failed|cancelled|expired;
GET /videos/{id}/content streams the MP4. `usage.cost` is the USD charge.

Paid-call safety: a submit whose response was lost (timeout after sending) raises SubmitUncertain,
which is never retried automatically — OpenRouter may already be generating (and billing) it.
"""

import base64
import os
from typing import BinaryIO

import httpx2

from workers.llm.base import ProviderRejected
from workers.media import frames
from workers.media.base import ProviderBusy, SubmitUncertain, VideoStatus

BASE_URL = "https://openrouter.ai/api/v1"
TERMINAL_FAILURES = {"failed", "cancelled", "expired"}


class OpenRouterVideo:
    name = "openrouter"

    def __init__(self, *, api_key: str, model: str, http_client=None):
        if not (api_key and model):
            raise ProviderRejected("OPENROUTER_API_KEY and OPENROUTER_VIDEO_MODEL must be set")
        self.model = model
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._http = http_client or httpx2.Client(timeout=httpx2.Timeout(60, connect=10))

    @classmethod
    def from_env(cls) -> "OpenRouterVideo":
        return cls(
            api_key=os.environ.get("OPENROUTER_API_KEY", ""),
            model=os.environ.get("OPENROUTER_VIDEO_MODEL", ""),
        )

    def submit(
        self,
        *,
        prompt: str,
        duration: int,
        resolution: str,
        aspect_ratio: str,
        first_frame: bytes | None,
    ) -> str:
        body = {
            "model": self.model,
            "prompt": prompt,
            "duration": duration,
            "resolution": resolution,
            "aspect_ratio": aspect_ratio,
        }
        if first_frame is not None:
            jpeg = frames.to_jpeg(first_frame, quality=92)
            body["frame_images"] = [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
                    },
                    "frame_type": "first_frame",
                }
            ]
        try:
            response = self._http.post(f"{BASE_URL}/videos", headers=self._headers, json=body)
        except (httpx2.ConnectError, httpx2.ConnectTimeout) as exc:  # never reached OpenRouter
            raise ProviderBusy(f"OpenRouter unreachable: {exc}") from exc
        except httpx2.TransportError as exc:
            raise SubmitUncertain(
                "The video request was sent but no reply arrived, so it may still be generating. "
                "Check the OpenRouter activity page before generating this clip again."
            ) from exc
        self._raise_for(response)
        job_id = response.json().get("id")
        if not job_id:
            raise ProviderRejected("OpenRouter accepted the request but returned no job id")
        return job_id

    def status(self, job_id: str) -> VideoStatus:
        try:
            response = self._http.get(f"{BASE_URL}/videos/{job_id}", headers=self._headers)
        except httpx2.TransportError as exc:
            raise ProviderBusy(f"OpenRouter unreachable: {exc}") from exc
        self._raise_for(response)
        data = response.json()
        state = data.get("status", "pending")
        if state in TERMINAL_FAILURES:
            return VideoStatus(
                "failed", error=data.get("error") or f"Video job {state}", cost_usd=0
            )
        cost = (data.get("usage") or {}).get("cost")
        if state == "completed":
            return VideoStatus("completed", cost_usd=float(cost) if cost is not None else None)
        return VideoStatus("in_progress" if state == "in_progress" else "pending")

    def download(self, job_id: str, dest: BinaryIO) -> int:
        written = 0
        try:
            with self._http.stream(
                "GET", f"{BASE_URL}/videos/{job_id}/content", headers=self._headers
            ) as response:
                self._raise_for(response)
                for chunk in response.iter_bytes():
                    dest.write(chunk)
                    written += len(chunk)
        except httpx2.TransportError as exc:
            raise ProviderBusy(f"Video download interrupted: {exc}") from exc
        return written

    @staticmethod
    def _raise_for(response: httpx2.Response) -> None:
        code = response.status_code
        if code < 400:
            return
        if code in (402, 403):
            raise ProviderRejected(f"OpenRouter credits or spend limit reached ({code}).")
        if code == 401:
            raise ProviderRejected("OpenRouter rejected the API key (401).")
        if code == 429 or code >= 500:
            raise ProviderBusy(f"OpenRouter busy ({code})")
        try:
            response.read()
            detail = response.json().get("error", {}).get("message", "")
        except ValueError:
            detail = ""
        raise ProviderRejected(
            f"OpenRouter rejected the request ({code}): {detail or 'no details'}"
        )
