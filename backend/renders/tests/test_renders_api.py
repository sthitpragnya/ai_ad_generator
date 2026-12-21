"""Final ad API (M4). Workflow starts are recorded, never sent; the workflow itself is covered in
workers/tests/test_render_workflow.py."""

import uuid

import pytest
from adgen_shared.timeline import voice_key
from django.utils import timezone

from assets.models import Asset
from renders.models import Render, VoiceLine
from renders.services import tts_model
from scenes.models import SceneClip
from studio import services as studio_services
from studio.models import Brief, GenerationJob, Storyboard

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def started(monkeypatch):
    calls = []

    async def fake_start(job):
        calls.append((job.pk, job.kind))

    monkeypatch.setattr(studio_services, "start_workflow", fake_start)
    return calls


@pytest.fixture
def alice(login):
    return login("a@test.dev")


@pytest.fixture
def bob(login):
    return login("b@test.dev")


def asset(project_id, user, kind="video", status="ready", origin="upload"):
    return Asset.objects.create(
        project_id=project_id,
        kind=kind,
        origin=origin,
        original_filename=f"x.{kind}",
        content_type={"video": "video/mp4", "audio": "audio/mpeg"}.get(kind, "image/png"),
        size_bytes=1,
        storage_key=f"k/{uuid.uuid4()}",
        status=status,
        created_by=user,
    )


def scene(cut=1.5, mode="image_to_video", vo="", title="", **over):
    return {
        "scene_id": str(uuid.uuid4()),
        "duration_seconds": cut,
        "shot_prompt": "Cola",
        "camera": "",
        "vo_line": vo,
        "on_screen_text": title,
        "generation_mode": mode,
        "asset_id": None,
        **over,
    }


@pytest.fixture
def board(alice):
    """Approved storyboard: two generated scenes (VO on the first) and one uploaded footage."""
    client, user = alice
    pid = client.post_json("/projects", {"name": "P"}).json()["id"]
    Brief.objects.create(project_id=pid, objective="Cola", duration_seconds=5, cta="Grab a Coke")
    footage = asset(pid, user)
    scenes = [
        scene(vo="Generation after generation", title="90s vibes"),
        scene(cut=1.0),
        scene(cut=2.0, mode="uploaded_footage", asset_id=footage.pk),
    ]
    sb = studio_services.create_version(
        project_id=pid, source="generated", content={"title": "T", "scenes": scenes}
    )
    Storyboard.objects.filter(pk=sb.pk).update(approved_at=timezone.now())
    return {"client": client, "user": user, "pid": pid, "scenes": scenes}


def approve_clip(b, i):
    return SceneClip.objects.create(
        project_id=b["pid"],
        scene_id=b["scenes"][i]["scene_id"],
        version=1,
        asset=asset(b["pid"], b["user"], origin="generated"),
        duration_seconds=5,
        cut_seconds=b["scenes"][i]["duration_seconds"],
        resolution="480p",
        approved_at=timezone.now(),
    )


def ready(b):
    approve_clip(b, 0)
    approve_clip(b, 1)
    return b


def plan(b):
    return b["client"].get_json(f"/projects/{b['pid']}/renders/plan").json()


# --- plan --------------------------------------------------------------------------------------


def test_plan_needs_an_approved_storyboard(alice):
    client, _ = alice
    pid = client.post_json("/projects", {"name": "P"}).json()["id"]
    assert client.get_json(f"/projects/{pid}/renders/plan").status_code == 409


def test_plan_reports_readiness_per_scene(board):
    approve_clip(board, 0)
    body = plan(board)
    assert body["ready"] is False
    assert [r["ready"] for r in body["scenes"]] == [True, False, True]
    assert body["scenes"][1]["problem"] == "no approved clip yet"
    assert body["scenes"][0]["clip_version"] == 1


def test_plan_defaults_settings_from_brief_and_brand_and_estimates_the_timeline(board):
    body = plan(ready(board))
    assert body["ready"] is True
    s = body["settings"]
    assert s["end_card_cta"] == "Grab a Coke" and s["voice"] == "coral"
    assert s["captions"] and s["end_card"] and s["default_transition"] == "cut"
    tl = body["timeline"]
    assert tl["total_seconds"] == pytest.approx(4.5 + 1.5)
    assert tl["voice"][0]["scene_id"] == board["scenes"][0]["scene_id"]
    assert body["tts"]["uncached_characters"] == len("Generation after generation")
    assert body["tts"]["estimate_usd"] > 0


def test_plan_counts_cached_voice_lines_as_free(board):
    ready(board)
    s = plan(board)["settings"]
    VoiceLine.objects.create(
        project_id=board["pid"],
        key=voice_key(
            "Generation after generation", s["voice"], s["voice_instructions"], tts_model()
        ),
        text="Generation after generation",
        voice=s["voice"],
        asset=asset(board["pid"], board["user"], kind="audio", origin="generated"),
        duration_seconds=1.8,
    )
    assert plan(board)["tts"] == {"uncached_characters": 0, "estimate_usd": 0}


# --- settings ----------------------------------------------------------------------------------


def settings_body(b, **over):
    return {**plan(b)["settings"], **over}


def test_settings_save_and_drive_the_estimate(board):
    ready(board)
    first = board["scenes"][0]["scene_id"]
    music = asset(board["pid"], board["user"], kind="audio")
    body = settings_body(
        board,
        default_transition="crossfade",
        transition_overrides={first: "dip_black"},
        music_asset_id=music.pk,
        end_card=False,
        voice="onyx",
    )
    resp = board["client"].put_json(f"/projects/{board['pid']}/render-settings", body)
    assert resp.status_code == 200, resp.json()
    after = plan(board)
    assert after["settings"]["voice"] == "onyx" and after["settings"]["music_asset_id"] == music.pk
    assert [t["kind"] for t in after["timeline"]["transitions"]] == ["fadeblack", "fade"]
    assert after["timeline"]["end_card"] is None


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"transition_overrides": {"not-a-scene": "wipe"}}, "scene"),
        ({"default_transition": "spin"}, None),
        ({"transition_seconds": 2}, None),
        ({"voice": "robot"}, None),
    ],
)
def test_settings_validation(board, over, message):
    resp = board["client"].put_json(
        f"/projects/{board['pid']}/render-settings", settings_body(board, **over)
    )
    assert resp.status_code in (400, 422)
    if message:
        assert message in resp.json()["detail"].lower()


@pytest.mark.parametrize("problem", ["other_project", "not_audio", "pending"])
def test_music_must_be_a_ready_audio_upload_of_this_project(board, alice, problem):
    client, user = alice
    if problem == "other_project":
        other = client.post_json("/projects", {"name": "Q"}).json()["id"]
        music = asset(other, user, kind="audio")
    elif problem == "not_audio":
        music = asset(board["pid"], user, kind="video")
    else:
        music = asset(board["pid"], user, kind="audio", status="pending")
    resp = client.put_json(
        f"/projects/{board['pid']}/render-settings",
        settings_body(board, music_asset_id=music.pk),
    )
    assert resp.status_code == 400 and "audio" in resp.json()["detail"].lower()


# --- render jobs -------------------------------------------------------------------------------


def test_render_refuses_until_every_scene_is_ready(board, started):
    approve_clip(board, 0)
    resp = board["client"].post_json(f"/projects/{board['pid']}/renders", {})
    assert resp.status_code == 409 and "scene 2" in resp.json()["detail"]
    assert started == []


def test_render_starts_a_job_with_a_full_snapshot(board, started):
    ready(board)
    resp = board["client"].post_json(f"/projects/{board['pid']}/renders", {})
    assert resp.status_code == 202, resp.json()
    job = GenerationJob.objects.get(pk=resp.json()["id"])
    assert started == [(job.pk, "render")] and job.scene_id is None
    data = job.input
    assert [s["scene_id"] for s in data["scenes"]] == [s["scene_id"] for s in board["scenes"]]
    assert data["scenes"][2]["clip_seconds"] is None  # footage is measured at render time
    assert data["options"]["end_card_cta"] == "Grab a Coke"
    assert data["storyboard_version"] == 1


def test_one_project_job_at_a_time(board):
    ready(board)
    assert board["client"].post_json(f"/projects/{board['pid']}/renders", {}).status_code == 202
    assert board["client"].post_json(f"/projects/{board['pid']}/renders", {}).status_code == 409


# --- versions ----------------------------------------------------------------------------------


def make_render(b, version):
    return Render.objects.create(
        project_id=b["pid"],
        version=version,
        asset=asset(b["pid"], b["user"], origin="generated"),
        duration_seconds=6,
        timeline={"warnings": ["Voiceover sped up to 1.1×"]},
        options={"voice": "coral"},
    )


def test_render_versions_and_one_final(board):
    make_render(board, 1)
    make_render(board, 2)
    c, pid = board["client"], board["pid"]

    listed = c.get_json(f"/projects/{pid}/renders").json()
    assert [r["version"] for r in listed] == [2, 1]
    assert listed[0]["warnings"] == ["Voiceover sped up to 1.1×"] and not listed[0]["final"]

    assert c.post_json(f"/projects/{pid}/renders/1/final", {}).json()["final"] is True
    assert c.post_json(f"/projects/{pid}/renders/2/final", {}).json()["final"] is True
    assert [r["final"] for r in c.get_json(f"/projects/{pid}/renders").json()] == [True, False]
    detail = c.get_json(f"/projects/{pid}/renders/2").json()
    assert detail["timeline"]["warnings"] and detail["asset_id"]
    assert c.get_json(f"/projects/{pid}/renders/9").status_code == 404


# --- tenant isolation --------------------------------------------------------------------------

CROSS_TENANT = [
    ("get", "/renders/plan", None),
    ("put", "/render-settings", {}),
    ("post", "/renders", {}),
    ("get", "/renders", None),
    ("get", "/renders/1", None),
    ("post", "/renders/1/final", {}),
]


@pytest.mark.parametrize(("method", "path", "body"), CROSS_TENANT)
def test_other_workspaces_get_404(board, bob, method, path, body):
    make_render(board, 1)
    client, _ = bob
    url = f"/projects/{board['pid']}{path}"
    if method == "get":
        resp = client.get_json(url)
    else:
        resp = getattr(client, f"{method}_json")(
            url, body if not path.endswith("settings") else settings_body(board)
        )
    assert resp.status_code == 404


# --- voices (Azure Speech / MAI-Voice) ---------------------------------------------------------


@pytest.fixture
def speech_voices(monkeypatch):
    """Live MAI-Voice setup with the resource's voice list mocked (no network)."""
    from renders import voices

    monkeypatch.setenv("MEDIA_PROVIDER", "live")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_TTS", "en-US-Ethan:MAI-Voice-2.1")
    listed = [
        {"ShortName": "en-US-Ethan:MAI-Voice-2.1", "DisplayName": "Ethan MAI-Voice-2.1",
         "Gender": "Male",
         "Locale": "en-US", "LocaleName": "English (United States)",
         "StyleList": ["excited", "happy"]},
        {"ShortName": "en-US-Ethan:MAI-Voice-2.1-Flash", "DisplayName": "Ethan", "Gender": "Male",
         "Locale": "en-US", "LocaleName": "English (United States)", "StyleList": ["excited"]},
        {"ShortName": "hi-IN-Kavya:MAI-Voice-2.1", "DisplayName": "Kavya", "Gender": "Female",
         "Locale": "hi-IN", "LocaleName": "Hindi (India)"},
        {"ShortName": "en-US-AvaNeural", "DisplayName": "Ava", "Gender": "Female",
         "Locale": "en-US", "LocaleName": "English (United States)"},
    ]  # fmt: skip
    monkeypatch.setattr(voices, "_fetch_voice_list", lambda: listed)
    voices.clear_cache()
    yield
    voices.clear_cache()


def test_openai_and_fake_setups_offer_the_openai_voices(board):
    body = plan(ready(board))
    assert body["options"]["tts_backend"] in ("fake", "openai")
    assert {"id": "coral", "label": "Coral", "styles": []} in body["options"]["voices"]


def test_speech_setup_offers_the_model_s_voices_with_their_styles(board, speech_voices):
    body = plan(ready(board))
    opts = body["options"]
    assert opts["tts_backend"] == "speech"
    assert [v["id"] for v in opts["voices"]] == ["en-US-Ethan", "hi-IN-Kavya"]
    assert opts["voices"][0]["styles"] == ["excited", "happy"]
    assert opts["voices"][0]["label"] == "Ethan · English (United States) · Male"
    # A voice saved under another backend falls back to the deployment's default voice.
    assert body["settings"]["voice"] == "en-US-Ethan"


def test_speech_settings_validate_voice_and_style(board, speech_voices):
    url = f"/projects/{board['pid']}/render-settings"
    ok = board["client"].put_json(
        url, settings_body(board, voice="en-US-Ethan", voice_style="excited")
    )
    assert ok.status_code == 200 and ok.json()["voice_style"] == "excited"
    bad_voice = board["client"].put_json(url, settings_body(board, voice="coral"))
    assert bad_voice.status_code == 400 and "voice" in bad_voice.json()["detail"].lower()
    bad_style = board["client"].put_json(
        url, settings_body(board, voice="hi-IN-Kavya", voice_style="excited")
    )
    assert bad_style.status_code == 400 and "style" in bad_style.json()["detail"].lower()


def test_render_job_snapshots_the_style(board, speech_voices):
    ready(board)
    board["client"].put_json(
        f"/projects/{board['pid']}/render-settings",
        settings_body(board, voice="en-US-Ethan", voice_style="happy"),
    )
    resp = board["client"].post_json(f"/projects/{board['pid']}/renders", {})
    opts = GenerationJob.objects.get(pk=resp.json()["id"]).input["options"]
    assert (opts["voice"], opts["voice_style"]) == ("en-US-Ethan", "happy")
