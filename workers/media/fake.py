"""Offline providers for tests and local dev (MEDIA_PROVIDER=fake). Triggers in prompts:
`[[content_filter]]` (image rejected), `[[video_fail]]` (video job fails), `[[qc_fail]]` (QC fails),
`[[tts_fail]]` (voiceover rejected).
"""

import hashlib
import io
import math
import struct
import tempfile
import uuid
import wave
from pathlib import Path
from typing import BinaryIO

from adgen_shared.scenes import QCDraft
from PIL import Image, ImageDraw

from workers.llm.base import ContentFiltered, LLMResult, ProviderRejected, Usage
from workers.media import frames
from workers.media.base import ImageResult, SpeechResult, VideoStatus


def _colour(text: str) -> tuple[int, int, int]:
    digest = hashlib.sha256(text.encode()).digest()
    return digest[0], digest[1], digest[2]


def _still(text: str, width: int, height: int) -> bytes:
    image = Image.new("RGB", (width, height), _colour(text))
    ImageDraw.Draw(image).text((24, 24), text[:80], fill=(255, 255, 255))
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


class FakeImage:
    name = "fake"
    model = "fake-image-1"

    def generate(self, *, prompt: str, width: int, height: int) -> ImageResult:
        if "[[content_filter]]" in prompt:
            raise ContentFiltered("Simulated image content filter (fake provider)")
        return ImageResult(_still(prompt, width, height), self.name, self.model)

    def edit(self, *, prompt: str, images: list[bytes], width: int, height: int) -> ImageResult:
        if "[[content_filter]]" in prompt:
            raise ContentFiltered("Simulated image content filter (fake provider)")
        return ImageResult(_still("edit: " + prompt, width, height), self.name, self.model)


class FakeVideo:
    """Completes on the second status poll. Job state lives in memory and in the job id, so a
    restarted worker still finishes in-flight fake jobs."""

    name = "fake"
    model = "fake-video-1"

    def __init__(self, price_per_second: dict[str, float]):
        self._prices = price_per_second
        self._polls: dict[str, int] = {}
        self._frames: dict[str, bytes] = {}

    def submit(self, *, prompt, duration, resolution, aspect_ratio, first_frame) -> str:
        outcome = "fail" if "[[video_fail]]" in prompt else "ok"
        job_id = f"fake-{outcome}-{duration}-{resolution}-{uuid.uuid4().hex[:8]}"
        if first_frame is not None:
            self._frames[job_id] = first_frame
        return job_id

    def status(self, job_id: str) -> VideoStatus:
        _, outcome, duration, resolution, _ = job_id.split("-")
        self._polls[job_id] = self._polls.get(job_id, 0) + 1
        if self._polls[job_id] < 2:
            return VideoStatus("in_progress")
        if outcome == "fail":
            return VideoStatus(
                "failed", error="Simulated video failure (fake provider)", cost_usd=0
            )
        return VideoStatus("completed", cost_usd=int(duration) * self._prices.get(resolution, 0))

    def download(self, job_id: str, dest: BinaryIO) -> int:
        still = self._frames.get(job_id) or _still(job_id, 432, 768)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clip.mp4"
            frames.make_test_video(still, seconds=1, path=path)
            data = path.read_bytes()
        dest.write(data)
        return len(data)


class FakeVision:
    name = "fake"
    model = "fake-vision-1"

    def complete_structured(self, *, system, user, schema, images=None):
        failing = "[[qc_fail]]" in user
        draft = QCDraft.model_validate(
            {
                "passes": not failing,
                "score": 3 if failing else 9,
                "summary": "Simulated QC failure" if failing else "Looks good (fake QC)",
                "issues": [{"type": "artifact", "detail": "Simulated artifact"}] if failing else [],
            }
        )
        return LLMResult(
            draft,
            Usage(prompt_tokens=100 * len(images or [1]), completion_tokens=30),
            self.name,
            self.model,
        )


class FakeTTS:
    """A soft 220 Hz tone lasting 0.35s per word (24 kHz mono, like the real service)."""

    name = "fake"
    model = "fake-tts"
    SECONDS_PER_WORD = 0.35
    RATE = 24000

    def synthesize(
        self, *, text: str, voice: str, instructions: str, style: str = ""
    ) -> SpeechResult:
        if "[[tts_fail]]" in text:
            raise ProviderRejected("The speech service rejected the request (400): fake failure")
        n = int(max(1, len(text.split())) * self.SECONDS_PER_WORD * self.RATE)
        samples = struct.pack(
            f"<{n}h", *(int(3000 * math.sin(2 * math.pi * 220 * i / self.RATE)) for i in range(n))
        )
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.RATE)
            w.writeframes(samples)
        return SpeechResult(
            buf.getvalue(), n / self.RATE, self.name, self.model, {"characters": len(text)}
        )
