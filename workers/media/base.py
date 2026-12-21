"""Provider-neutral media types and errors.

Reuses the LLM layer's non-retryable errors (ContentFiltered, ProviderRejected). `ProviderBusy`
is retryable (Temporal backs off). `SubmitUncertain` means a paid submit may or may not have been
accepted: never retried automatically, so a lost response can't double-charge.
"""

import os
from dataclasses import dataclass, field
from typing import BinaryIO, Literal, Protocol

from workers.llm.base import LLMError


class ProviderBusy(Exception):
    """429 / 5xx / connection refused — safe to retry."""


class SubmitUncertain(LLMError):
    code = "submit_uncertain"


@dataclass(frozen=True)
class ImageResult:
    png: bytes
    provider: str
    model: str
    usage: dict = field(default_factory=lambda: {"images": 1})


@dataclass(frozen=True)
class SpeechResult:
    wav: bytes
    seconds: float
    provider: str
    model: str
    usage: dict = field(default_factory=dict)


VideoState = Literal["pending", "in_progress", "completed", "failed"]


@dataclass(frozen=True)
class VideoStatus:
    state: VideoState
    error: str = ""
    cost_usd: float | None = None


class ImageProvider(Protocol):
    name: str
    model: str

    def generate(self, *, prompt: str, width: int, height: int) -> ImageResult: ...

    def edit(self, *, prompt: str, images: list[bytes], width: int, height: int) -> ImageResult: ...


class TTSProvider(Protocol):
    name: str
    model: str

    def synthesize(
        self, *, text: str, voice: str, instructions: str, style: str = ""
    ) -> SpeechResult: ...


class VideoProvider(Protocol):
    name: str
    model: str

    def submit(
        self,
        *,
        prompt: str,
        duration: int,
        resolution: str,
        aspect_ratio: str,
        first_frame: bytes | None,
    ) -> str: ...

    def status(self, job_id: str) -> VideoStatus: ...

    def download(self, job_id: str, dest: BinaryIO) -> int: ...


def media_mode() -> str:
    """`MEDIA_PROVIDER=live|fake` (default fake: dev and tests never spend by accident)."""
    mode = os.environ.get("MEDIA_PROVIDER", "fake").lower()
    if mode not in ("live", "fake"):
        raise ValueError(f"Unknown MEDIA_PROVIDER {mode!r}")
    return mode


def price_per_second() -> dict[str, float]:
    return {
        "480p": float(os.environ.get("PRICE_VIDEO_PER_SECOND_480P_USD", "0.05")),
        "768p": float(os.environ.get("PRICE_VIDEO_PER_SECOND_768P_USD", "0.10")),
    }


def get_image_provider() -> ImageProvider:
    if media_mode() == "live":
        from workers.media.mai import MaiImage

        return MaiImage.from_env()
    from workers.media.fake import FakeImage

    return FakeImage()


_fake_video = None


def get_video_provider() -> VideoProvider:
    global _fake_video
    if media_mode() == "live":
        from workers.media.openrouter import OpenRouterVideo

        return OpenRouterVideo.from_env()
    from workers.media.fake import FakeVideo

    if _fake_video is None:  # keeps its in-memory job table across activities in one process
        _fake_video = FakeVideo(price_per_second=price_per_second())
    return _fake_video


def get_tts_provider() -> TTSProvider:
    if media_mode() == "live":
        from adgen_shared.providers import azure_model_from_env, tts_spec

        from workers.media.tts import AzureSpeechTTS, AzureTTS

        if tts_spec(azure_model_from_env("tts").deployment).backend == "speech":
            return AzureSpeechTTS.from_env()
        return AzureTTS.from_env()
    from workers.media.fake import FakeTTS

    return FakeTTS()


def get_vision_llm():
    if media_mode() == "live":
        from workers.llm.azure import AzureOpenAILLM

        return AzureOpenAILLM.vision_from_env()
    from workers.media.fake import FakeVision

    return FakeVision()
