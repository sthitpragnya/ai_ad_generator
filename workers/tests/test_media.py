"""Media providers: MAI image (Azure), OpenRouter video, vision QC, fakes and ffmpeg helpers.
Mock HTTP transports only — no network, no paid calls."""

import base64
import io
import json

import httpx2
import pytest
from adgen_shared.scenes import QCDraft, cut_problem, generated_seconds, qc_from_llm
from PIL import Image

from workers.llm.azure import AzureOpenAILLM
from workers.llm.base import ContentFiltered, ProviderRejected
from workers.media import frames
from workers.media.base import ProviderBusy, SubmitUncertain
from workers.media.fake import FakeImage, FakeVideo, FakeVision
from workers.media.mai import MaiImage
from workers.media.openrouter import OpenRouterVideo


def png(w=864, h=1536, colour=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(buf, "PNG")
    return buf.getvalue()


def size_of(data: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(data)).size


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# --- shared scene rules ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "seconds", "ok"),
    [
        ("image_to_video", 1, True),
        ("image_to_video", 2.5, True),
        ("image_to_video", 15, True),
        ("text_to_video", 8, True),
        ("still", 1.5, True),
        ("image_to_video", 0.5, False),
        ("image_to_video", 15.5, False),
        ("image_to_video", 2.3, False),
        ("still", 16, False),
        ("uploaded_footage", 0.7, True),
    ],
)
def test_cut_length_rule(mode, seconds, ok):
    assert (cut_problem(mode, seconds) is None) is ok


@pytest.mark.parametrize(
    ("mode", "cut", "generated"),
    [
        ("image_to_video", 2, 5),  # the model's minimum; trimmed in the edit
        ("image_to_video", 4.5, 5),
        ("image_to_video", 5, 6),  # +0.5s handle for transitions, rounded up
        ("text_to_video", 7.5, 8),
        ("image_to_video", 15, 15),  # the model's maximum: no handle left
        ("still", 2, 2.5),  # rendered locally, so no 5s minimum
        ("still", 15, 15),
    ],
)
def test_generated_length_covers_the_cut_plus_a_handle(mode, cut, generated):
    assert generated_seconds(mode, cut) == generated


def test_qc_report_validates_score_and_issue_types():
    report = qc_from_llm(
        QCDraft.model_validate(
            {
                "passes": False,
                "score": 4,
                "summary": "Mangled bottle",
                "issues": [{"type": "artifact", "detail": "Warped label"}],
            }
        )
    )
    assert report.passes is False and report.issues[0].type == "artifact"
    with pytest.raises(ValueError):
        qc_from_llm({"passes": True, "score": 11, "summary": "", "issues": []})


# --- frames helpers ----------------------------------------------------------------------------


def test_fit_resizes_and_centre_crops_to_the_target():
    assert size_of(frames.fit_png(png(1024, 1024), 864, 1536)) == (864, 1536)
    same = png()
    assert frames.fit_png(same, 864, 1536) == same  # already the right size: untouched


def test_test_video_and_frame_extraction_round_trip(tmp_path):
    path = tmp_path / "clip.mp4"
    frames.make_test_video(png(), seconds=2, path=path)

    stills = frames.extract_frames(path, count=4)

    assert path.stat().st_size > 0 and len(stills) == 4
    assert all(s[:2] == b"\xff\xd8" for s in stills)  # JPEG


# --- MAI image (Azure) -------------------------------------------------------------------------


def mai(handler):
    return MaiImage(
        endpoint="https://unit.services.ai.azure.com/openai/v1/chat/completions",
        api_key="secret",
        deployment="MAI-Image-2.6",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def test_mai_generate_posts_json_to_the_mai_route_and_returns_a_9x16_png():
    seen = {}

    def handler(request):
        seen["url"], seen["key"] = str(request.url), request.headers.get("api-key")
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, json={"data": [{"b64_json": b64(png(864, 1536))}]})

    result = mai(handler).generate(prompt="A cola bottle", width=864, height=1536)

    assert seen["url"] == "https://unit.services.ai.azure.com/mai/v1/images/generations"
    assert seen["key"] == "secret"
    assert seen["body"] == {
        "model": "MAI-Image-2.6",
        "prompt": "A cola bottle",
        "width": 864,
        "height": 1536,
    }
    assert size_of(result.png) == (864, 1536) and result.usage == {"images": 1}


def test_mai_edit_sends_multipart_with_one_image_part_per_reference_and_normalises_size():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["type"] = request.headers["content-type"]
        seen["body"] = request.content
        return httpx2.Response(200, json={"data": [{"b64_json": b64(png(1024, 1024))}]})

    result = mai(handler).edit(prompt="Brighter", images=[png(), png()], width=864, height=1536)

    assert seen["url"].endswith("/mai/v1/images/edits")
    assert seen["type"].startswith("multipart/form-data")
    assert seen["body"].count(b'name="image"') == 2 and b'name="model"' in seen["body"]
    assert size_of(result.png) == (864, 1536)


def test_mai_surfaces_a_400_message_as_a_rejection():
    def handler(request):
        return httpx2.Response(400, json={"error": {"message": "Prompt violates content policy"}})

    with pytest.raises(ProviderRejected, match="content policy"):
        mai(handler).generate(prompt="x", width=864, height=1536)


def test_mai_rate_limits_and_server_errors_are_retryable():
    for status in (429, 503):
        with pytest.raises(ProviderBusy):
            mai(lambda r, s=status: httpx2.Response(s, text="busy")).generate(
                prompt="x", width=864, height=1536
            )


# --- OpenRouter video --------------------------------------------------------------------------


def router(handler):
    return OpenRouterVideo(
        api_key="or-secret",
        model="minimax/hailuo-3-max",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def test_openrouter_submit_sends_the_first_frame_as_a_data_url():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx2.Response(202, json={"id": "job-1", "status": "pending"})

    job_id = router(handler).submit(
        prompt="Slow push-in",
        duration=5,
        resolution="480p",
        aspect_ratio="9:16",
        first_frame=png(),
    )

    body = seen["body"]
    assert job_id == "job-1"
    assert seen["url"] == "https://openrouter.ai/api/v1/videos"
    assert seen["auth"] == "Bearer or-secret"
    assert {k: body[k] for k in ("model", "prompt", "duration", "resolution", "aspect_ratio")} == {
        "model": "minimax/hailuo-3-max",
        "prompt": "Slow push-in",
        "duration": 5,
        "resolution": "480p",
        "aspect_ratio": "9:16",
    }
    frame = body["frame_images"][0]
    assert frame["frame_type"] == "first_frame" and frame["type"] == "image_url"
    assert frame["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_openrouter_text_to_video_omits_frame_images():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx2.Response(202, json={"id": "job-2"})

    router(handler).submit(
        prompt="p", duration=6, resolution="768p", aspect_ratio="9:16", first_frame=None
    )

    assert "frame_images" not in seen["body"]


@pytest.mark.parametrize("status", [402, 403])
def test_openrouter_credit_and_spend_limit_errors_are_non_retryable(status):
    def handler(request):
        return httpx2.Response(status, json={"error": {"code": status, "message": "nope"}})

    with pytest.raises(ProviderRejected, match="credits or spend limit"):
        router(handler).submit(
            prompt="p", duration=5, resolution="480p", aspect_ratio="9:16", first_frame=None
        )


def test_openrouter_429_is_retryable_and_a_lost_response_is_uncertain():
    with pytest.raises(ProviderBusy):
        router(lambda r: httpx2.Response(429, json={"error": {"message": "slow"}})).submit(
            prompt="p", duration=5, resolution="480p", aspect_ratio="9:16", first_frame=None
        )

    def timeout(request):
        raise httpx2.ReadTimeout("no response", request=request)

    with pytest.raises(SubmitUncertain):
        router(timeout).submit(
            prompt="p", duration=5, resolution="480p", aspect_ratio="9:16", first_frame=None
        )


def test_openrouter_status_reports_cost_and_maps_terminal_failures():
    replies = iter(
        [
            {"id": "j", "status": "in_progress"},
            {"id": "j", "status": "completed", "usage": {"cost": 0.25}},
            {"id": "j", "status": "expired"},
        ]
    )
    video = router(lambda r: httpx2.Response(200, json=next(replies)))

    assert video.status("j").state == "in_progress"
    done = video.status("j")
    assert done.state == "completed" and done.cost_usd == 0.25
    expired = video.status("j")
    assert expired.state == "failed" and "expired" in expired.error and expired.cost_usd == 0


def test_openrouter_download_streams_the_content():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx2.Response(200, content=b"MP4DATA")

    out = io.BytesIO()
    assert router(handler).download("job-9", out) == 7
    assert out.getvalue() == b"MP4DATA" and seen["url"].endswith("/videos/job-9/content")


# --- vision QC through the Azure chat adapter --------------------------------------------------


def test_vision_call_sends_images_as_data_url_content_parts():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        content = json.dumps({"passes": True, "score": 9, "summary": "Good", "issues": []})
        return httpx2.Response(
            200,
            json={
                "id": "c",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
                "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940},
            },
        )

    llm = AzureOpenAILLM(
        endpoint="https://unit.services.ai.azure.com",
        api_key="k",
        deployment="gpt-5.4-mini",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )
    result = llm.complete_structured(
        system="s", user="check", schema=QCDraft, images=[frames.to_jpeg(png())]
    )

    parts = seen["body"]["messages"][1]["content"]
    assert parts[0] == {"type": "text", "text": "check"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert result.output.passes is True


# --- fakes -------------------------------------------------------------------------------------


def test_fake_image_is_a_deterministic_9x16_png():
    one = FakeImage().generate(prompt="Scene 1 beach", width=864, height=1536)
    two = FakeImage().generate(prompt="Scene 1 beach", width=864, height=1536)

    assert one.png == two.png and size_of(one.png) == (864, 1536)
    assert size_of(FakeImage().edit(prompt="x", images=[png()], width=864, height=1536).png) == (
        864,
        1536,
    )


def test_fake_image_honours_the_content_filter_trigger():
    with pytest.raises(ContentFiltered):
        FakeImage().generate(prompt="x [[content_filter]]", width=864, height=1536)


def test_fake_video_completes_after_two_polls_with_a_cost_and_a_real_mp4(tmp_path):
    video = FakeVideo(price_per_second={"480p": 0.05, "768p": 0.1})
    job = video.submit(
        prompt="p", duration=5, resolution="480p", aspect_ratio="9:16", first_frame=png()
    )

    states = [video.status(job).state for _ in range(3)]
    out = io.BytesIO()
    video.download(job, out)

    assert states == ["in_progress", "completed", "completed"]
    assert video.status(job).cost_usd == pytest.approx(0.25)
    path = tmp_path / "v.mp4"
    path.write_bytes(out.getvalue())
    assert len(frames.extract_frames(path, count=2)) == 2


def test_fake_video_failure_trigger():
    video = FakeVideo(price_per_second={"480p": 0.05})
    job = video.submit(
        prompt="x [[video_fail]]",
        duration=5,
        resolution="480p",
        aspect_ratio="9:16",
        first_frame=None,
    )
    video.status(job)
    final = video.status(job)
    assert final.state == "failed" and final.cost_usd == 0


def test_fake_vision_passes_unless_triggered():
    vision = FakeVision()
    ok = vision.complete_structured(system="s", user="fine", schema=QCDraft, images=[b"x"])
    bad = vision.complete_structured(
        system="s", user="x [[qc_fail]]", schema=QCDraft, images=[b"x"]
    )
    assert ok.output.passes is True and bad.output.passes is False and bad.output.issues


def test_still_render_is_a_1080x1920_mp4_of_the_requested_length(tmp_path):
    import imageio_ffmpeg

    for motion in ("push_in", "pull_out", "pan_left", "pan_right"):
        path = tmp_path / f"{motion}.mp4"
        frames.render_still(png(), seconds=1.5, motion=motion, path=path)

        n, secs = imageio_ffmpeg.count_frames_and_secs(str(path))
        assert abs(secs - 1.5) < 0.1 and n == 45
        assert Image.open(io.BytesIO(frames.extract_frames(path, count=1)[0])).size == (1080, 1920)
