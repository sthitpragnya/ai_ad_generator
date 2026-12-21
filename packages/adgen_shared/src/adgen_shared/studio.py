"""Brief, concept and storyboard schemas shared by the API and the workers.

Two families:
- Domain models (`BriefIn`, `ConceptSet`, `StoryboardContent`, ...) carry every constraint and
  are what gets stored and served.
- LLM drafts (`ConceptSetDraft`, `StoryboardDraft`) are the structured-output schemas sent to the
  model. Strict structured outputs reject many JSON-schema keywords, so drafts are constraint-free;
  their output is always validated into a domain model before use.
"""

import uuid
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

DURATION_TOLERANCE = 0.2
MAX_SCENES = 12

GenerationMode = Literal["image_to_video", "text_to_video", "still", "uploaded_footage"]


def _text(max_length: int, *, required: bool = False):
    return Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1 if required else 0, max_length=max_length
        ),
    ]


# --- brief -------------------------------------------------------------------------------------


class BriefIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: _text(2000, required=True)
    audience: _text(500) = ""
    platform: _text(60) = ""
    duration_seconds: int = Field(ge=5, le=120)
    key_message: _text(500) = ""
    cta: _text(200) = ""
    mandatory_points: list[_text(200, required=True)] = Field(default_factory=list, max_length=10)
    notes: _text(2000) = ""


# --- concepts ----------------------------------------------------------------------------------


class Concept(BaseModel):
    title: _text(120, required=True)
    hook: _text(500, required=True)
    angle: _text(1000, required=True)
    emotion: _text(120)
    cta: _text(200)
    rationale: _text(1000)


class ConceptSet(BaseModel):
    concepts: list[Concept] = Field(min_length=3, max_length=5)


class ConceptDraft(BaseModel):
    title: str
    hook: str
    angle: str
    emotion: str
    cta: str
    rationale: str


class ConceptSetDraft(BaseModel):
    concepts: list[ConceptDraft]


def concept_set_from_llm(data: ConceptSetDraft | dict) -> ConceptSet:
    if isinstance(data, BaseModel):
        data = data.model_dump()
    return ConceptSet.model_validate(data)


# --- storyboard --------------------------------------------------------------------------------


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_id: uuid.UUID
    duration_seconds: float = Field(ge=1, le=30)
    shot_prompt: _text(2000, required=True)
    camera: _text(300) = ""
    vo_line: _text(500) = ""
    on_screen_text: _text(200) = ""
    generation_mode: GenerationMode = "image_to_video"
    asset_id: int | None = None

    @model_validator(mode="after")
    def _footage_needs_asset(self):
        if self.generation_mode == "uploaded_footage" and self.asset_id is None:
            raise ValueError("uploaded_footage scenes need an asset_id")
        return self


class StoryboardContent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: _text(200, required=True)
    scenes: list[Scene] = Field(min_length=1, max_length=MAX_SCENES)

    @model_validator(mode="after")
    def _unique_scene_ids(self):
        ids = [s.scene_id for s in self.scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("scene_ids must be unique")
        return self

    @property
    def total_seconds(self) -> float:
        return sum(s.duration_seconds for s in self.scenes)


def duration_problem(content: StoryboardContent, brief_seconds: int) -> str | None:
    """None when the storyboard runs within ±20% of the brief, else a human-readable reason."""
    low, high = brief_seconds * (1 - DURATION_TOLERANCE), brief_seconds * (1 + DURATION_TOLERANCE)
    total = content.total_seconds
    if low - 1e-9 <= total <= high + 1e-9:
        return None
    return (
        f"Scenes add up to {total:g}s; the brief asks for {brief_seconds}s "
        f"(allowed {low:g}–{high:g}s)."
    )


class SceneDraft(BaseModel):
    scene_id: str | None
    duration_seconds: float
    shot_prompt: str
    camera: str
    vo_line: str
    on_screen_text: str
    generation_mode: GenerationMode
    asset_id: int | None


class StoryboardDraft(BaseModel):
    title: str
    scenes: list[SceneDraft]


def draft_to_content(
    draft: StoryboardDraft, known_scene_ids: Iterable[str] = ()
) -> StoryboardContent:
    """Keep ids the model echoed back from the source storyboard (once each); mint the rest.

    Stable scene ids let M3's per-scene keyframes/videos survive later storyboard versions.
    """
    known = {str(i) for i in known_scene_ids}
    used: set[str] = set()
    scenes = []
    for s in draft.scenes:
        sid = s.scene_id if s.scene_id in known and s.scene_id not in used else None
        sid = sid or str(uuid.uuid4())
        used.add(sid)
        scenes.append({**s.model_dump(), "scene_id": sid})
    return StoryboardContent.model_validate({"title": draft.title, "scenes": scenes})


def out_of_scope_changes(
    old: StoryboardContent, new: StoryboardContent, scope: Iterable[str]
) -> list[str]:
    """Scene ids outside `scope` that a scoped refinement edited or removed (new scenes are ok)."""
    scope_ids = {str(i) for i in scope}
    new_by_id = {str(s.scene_id): s for s in new.scenes}
    changed = [
        str(s.scene_id)
        for s in old.scenes
        if str(s.scene_id) not in scope_ids and new_by_id.get(str(s.scene_id)) != s
    ]
    return sorted(changed)


class RefineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instructions: _text(2000, required=True)
    scene_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_SCENES)
