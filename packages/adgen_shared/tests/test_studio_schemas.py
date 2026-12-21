import uuid

import pytest
from adgen_shared.studio import (
    BriefIn,
    ConceptSet,
    RefineRequest,
    SceneDraft,
    StoryboardContent,
    StoryboardDraft,
    concept_set_from_llm,
    draft_to_content,
    duration_problem,
    out_of_scope_changes,
)
from pydantic import ValidationError


def scene(**over):
    base = {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": 5,
        "shot_prompt": "Close-up of the product on a sunny table",
        "camera": "slow push-in",
        "vo_line": "Meet your new favourite drink.",
        "on_screen_text": "",
        "generation_mode": "image_to_video",
        "asset_id": None,
    }
    return {**base, **over}


def board(*scenes, title="Summer launch"):
    return StoryboardContent.model_validate({"title": title, "scenes": list(scenes)})


# --- brief -------------------------------------------------------------------------------------


def test_brief_requires_an_objective_and_a_duration_within_5_to_120_seconds():
    BriefIn(objective="Launch the summer flavour", duration_seconds=30)
    for bad in (4, 121):
        with pytest.raises(ValidationError):
            BriefIn(objective="x", duration_seconds=bad)
    with pytest.raises(ValidationError):
        BriefIn(objective="   ", duration_seconds=30)


def test_brief_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        BriefIn(objective="x", duration_seconds=30, aspect_ratio="16:9")


# --- concepts ----------------------------------------------------------------------------------


def concept(i):
    return {
        "title": f"Angle {i}",
        "hook": "Hook",
        "angle": "Angle",
        "emotion": "Joy",
        "cta": "Buy now",
        "rationale": "Because",
    }


def test_concept_set_from_llm_accepts_three_to_five_concepts():
    assert len(concept_set_from_llm({"concepts": [concept(i) for i in range(3)]}).concepts) == 3
    for n in (2, 6):
        with pytest.raises(ValidationError):
            concept_set_from_llm({"concepts": [concept(i) for i in range(n)]})


def test_concept_set_rejects_blank_titles():
    with pytest.raises(ValidationError):
        ConceptSet.model_validate(
            {"concepts": [concept(0), concept(1), {**concept(2), "title": ""}]}
        )


# --- storyboard content ------------------------------------------------------------------------


def test_storyboard_needs_one_to_twelve_scenes():
    board(scene())
    with pytest.raises(ValidationError):
        board()
    with pytest.raises(ValidationError):
        board(*[scene() for _ in range(13)])


def test_storyboard_rejects_duplicate_scene_ids():
    dup = str(uuid.uuid4())
    with pytest.raises(ValidationError, match="unique"):
        board(scene(scene_id=dup), scene(scene_id=dup))


def test_uploaded_footage_scenes_require_an_asset():
    with pytest.raises(ValidationError, match="asset"):
        board(scene(generation_mode="uploaded_footage", asset_id=None))
    board(scene(generation_mode="uploaded_footage", asset_id=7))


def test_scene_duration_must_be_between_1_and_30_seconds():
    for bad in (0.5, 31):
        with pytest.raises(ValidationError):
            board(scene(duration_seconds=bad))


def test_duration_problem_allows_twenty_percent_either_side_of_the_brief():
    content = board(scene(duration_seconds=12), scene(duration_seconds=12))  # 24s total
    assert duration_problem(content, brief_seconds=30) is None  # 30 * 0.8 = 24
    assert duration_problem(content, brief_seconds=20) is None  # 20 * 1.2 = 24
    assert "24" in duration_problem(content, brief_seconds=31)
    assert duration_problem(content, brief_seconds=19) is not None


# --- LLM drafts → content ----------------------------------------------------------------------


def draft_scene(scene_id=None, **over):
    data = scene(**over)
    data["scene_id"] = scene_id
    return SceneDraft.model_validate(data)


def test_draft_to_content_assigns_fresh_ids_to_new_scenes_and_keeps_known_ones():
    known = str(uuid.uuid4())
    draft = StoryboardDraft(
        title="T",
        scenes=[draft_scene(known), draft_scene(None), draft_scene("not-a-real-id")],
    )

    content = draft_to_content(draft, known_scene_ids={known})

    ids = [str(s.scene_id) for s in content.scenes]
    assert ids[0] == known
    assert ids[1] != known and ids[2] not in (known, "not-a-real-id")
    assert len(set(ids)) == 3


def test_draft_to_content_never_duplicates_an_id_repeated_by_the_model():
    known = str(uuid.uuid4())
    draft = StoryboardDraft(title="T", scenes=[draft_scene(known), draft_scene(known)])

    content = draft_to_content(draft, known_scene_ids={known})

    assert str(content.scenes[0].scene_id) == known
    assert str(content.scenes[1].scene_id) != known


def test_llm_draft_schemas_carry_no_constraints_for_strict_structured_output():
    schema = str(StoryboardDraft.model_json_schema())
    for keyword in ("minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum"):
        assert keyword not in schema


# --- scoped refinement -------------------------------------------------------------------------


def test_out_of_scope_changes_flags_edited_or_removed_scenes_outside_the_scope():
    a, b, c = scene(), scene(), scene()
    old = board(a, b, c)
    new = board({**a, "vo_line": "changed"}, {**b, "camera": "changed"})  # c removed

    assert out_of_scope_changes(old, new, scope={a["scene_id"]}) == sorted(
        [b["scene_id"], c["scene_id"]]
    )


def test_out_of_scope_changes_allows_new_scenes_and_in_scope_edits():
    a, b = scene(), scene()
    old = board(a, b)
    new = board({**a, "shot_prompt": "new"}, b, scene())

    assert out_of_scope_changes(old, new, scope={a["scene_id"]}) == []


def test_refine_request_limits_instructions_to_2000_chars():
    RefineRequest(instructions="Make scene 2 punchier")
    with pytest.raises(ValidationError):
        RefineRequest(instructions="x" * 2001)
    with pytest.raises(ValidationError):
        RefineRequest(instructions="  ")
