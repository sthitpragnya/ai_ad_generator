"""Per-scene generation rules and the QC report schema (M3), shared by API and workers."""

import math
from typing import Literal

from pydantic import BaseModel, Field

# Cuts vs generated clips: a scene's `duration_seconds` is its *cut* on the timeline (1–15s in
# half-second steps). Video models only render whole seconds from 5 to 15, so the clip is generated
# longer (cut + a transition handle, at least 5s) and trimmed in assembly. "still" scenes are the
# approved keyframe with a slow camera move, rendered locally with ffmpeg (no video model, no cost).
VIDEO_MIN_SECONDS = 5  # minimax/hailuo-3-max
VIDEO_MAX_SECONDS = 15
CUT_MIN_SECONDS = 1
CUT_MAX_SECONDS = 15
CUT_STEP = 0.5
HANDLE_SECONDS = 0.5
RESOLUTIONS = ("480p", "768p")
STILL_MOTIONS = ("push_in", "pull_out", "pan_left", "pan_right")
KEYFRAME_SIZE = (864, 1536)  # 9:16, within MAI-Image-2.6's limits (each side ≥768, ≤2.36 MP)
KEYFRAME_MODES = ("image_to_video", "still")
MAX_QC_RETRIES = 2  # keyframes only; clips are flagged, never auto-retried
MAX_REFERENCE_IMAGES = 4

IssueType = Literal["prompt_mismatch", "artifact", "text_or_logo", "brand", "composition", "other"]


def cut_problem(generation_mode: str, seconds: float) -> str | None:
    """None when this scene's cut length can be produced (uploaded footage is free-form)."""
    if generation_mode == "uploaded_footage":
        return None
    on_step = float(seconds / CUT_STEP).is_integer()
    if on_step and CUT_MIN_SECONDS <= seconds <= CUT_MAX_SECONDS:
        return None
    return (
        f"Cuts must be {CUT_MIN_SECONDS}–{CUT_MAX_SECONDS}s in half-second steps "
        f"(this one is {seconds:g}s)."
    )


def generated_seconds(generation_mode: str, cut: float) -> float:
    """Length to generate for a cut: video is whole seconds ≥5 (trimmed later); stills are
    rendered to exactly cut + handle."""
    if generation_mode == "still":
        return min(CUT_MAX_SECONDS, cut + HANDLE_SECONDS)
    return int(min(VIDEO_MAX_SECONDS, max(VIDEO_MIN_SECONDS, math.ceil(cut + HANDLE_SECONDS))))


class QCIssue(BaseModel):
    type: IssueType
    detail: str = Field(max_length=500)


class QCReport(BaseModel):
    passes: bool
    score: int = Field(ge=0, le=10)
    issues: list[QCIssue] = Field(default_factory=list, max_length=10)
    summary: str = Field(max_length=1000)


class QCIssueDraft(BaseModel):
    type: IssueType
    detail: str


class QCDraft(BaseModel):
    """Constraint-free structured-output schema sent to the vision model."""

    passes: bool
    score: int
    issues: list[QCIssueDraft]
    summary: str


def qc_from_llm(data: QCDraft | dict) -> QCReport:
    if isinstance(data, BaseModel):
        data = data.model_dump()
    return QCReport.model_validate(data)
