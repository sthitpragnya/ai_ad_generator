"""TTS provider (M4): Azure gpt-4o-mini-tts adapter (mocked HTTP) and the offline fake."""

import io
import json
import struct
import wave

import httpx2
import pytest

from workers.llm.base import ContentFiltered, ProviderRejected
from workers.media.base import ProviderBusy, get_tts_provider
from workers.media.fake import FakeTTS
from workers.media.tts import AzureTTS, normalise_wav


def _wav(seconds: float, rate: int = 24000, bogus_header: bool = False) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    data = buf.getvalue()
    if bogus_header:  # streamed WAVs carry 0xFFFFFFFF sizes
        data = (
            data[:4]
            + struct.pack("<I", 0xFFFFFFFF)
            + data[8:40]
            + struct.pack("<I", 0xFFFFFFFF)
            + data[44:]
        )
    return data


def _tts(handler) -> AzureTTS:
    return AzureTTS(
        endpoint="https://res.services.ai.azure.com/openai/v1/chat/completions",
        api_key="k",
        deployment="gpt-4o-mini-tts",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def test_azure_tts_posts_to_the_v1_speech_route_and_measures_the_audio():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("api-key")
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, content=_wav(1.5), headers={"content-type": "audio/wav"})

    result = _tts(handler).synthesize(text="Grab a Coke", voice="coral", instructions="Upbeat")
    assert seen["url"] == "https://res.services.ai.azure.com/openai/v1/audio/speech"
    assert seen["key"] == "k"
    assert seen["body"] == {
        "model": "gpt-4o-mini-tts",
        "input": "Grab a Coke",
        "voice": "coral",
        "instructions": "Upbeat",
        "response_format": "wav",
    }
    assert result.seconds == pytest.approx(1.5, abs=0.01)
    assert result.usage == {"characters": len("Grab a Coke")}
    assert (result.provider, result.model) == ("azure_openai", "gpt-4o-mini-tts")
    with wave.open(io.BytesIO(result.wav)) as w:
        assert w.getnframes() == 36000


def test_streamed_wav_with_placeholder_sizes_is_normalised():
    wav, seconds = normalise_wav(_wav(2.0, bogus_header=True))
    assert seconds == pytest.approx(2.0, abs=0.01)
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getnframes() == 48000


def test_instructions_are_omitted_when_empty():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, content=_wav(0.5))

    _tts(handler).synthesize(text="hi", voice="alloy", instructions="")
    assert "instructions" not in seen["body"]


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (400, {"error": {"code": "content_filter", "message": "filtered"}}, ContentFiltered),
        (400, {"error": {"message": "bad voice"}}, ProviderRejected),
        (404, {"error": {"message": "DeploymentNotFound"}}, ProviderRejected),
        (429, {}, ProviderBusy),
        (503, {}, ProviderBusy),
    ],
)
def test_azure_tts_error_mapping(status, body, error):
    tts = _tts(lambda request: httpx2.Response(status, json=body))
    with pytest.raises(error):
        tts.synthesize(text="hi", voice="alloy", instructions="")


def test_missing_deployment_is_a_clear_rejection():
    with pytest.raises(ProviderRejected, match="AZURE_OPENAI_DEPLOYMENT_TTS"):
        AzureTTS(endpoint="https://x.services.ai.azure.com", api_key="k", deployment="")


def test_fake_tts_lasts_by_word_count_and_has_a_failure_trigger():
    result = FakeTTS().synthesize(text="one two three four", voice="alloy", instructions="")
    assert result.seconds == pytest.approx(1.4, abs=0.01)
    with wave.open(io.BytesIO(result.wav)) as w:
        assert w.getnchannels() == 1
    with pytest.raises(ProviderRejected):
        FakeTTS().synthesize(text="x [[tts_fail]]", voice="alloy", instructions="")


def test_tts_provider_follows_media_mode(monkeypatch):
    monkeypatch.setenv("MEDIA_PROVIDER", "fake")
    assert isinstance(get_tts_provider(), FakeTTS)


# --- Azure Speech (MAI-Voice) ------------------------------------------------------------------

from workers.media.tts import AzureSpeechTTS  # noqa: E402


def _speech(handler, endpoint="https://res-1.cognitiveservices.azure.com/"):
    return AzureSpeechTTS(
        endpoint=endpoint,
        api_key="sk",
        model="MAI-Voice-2.1",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


def test_speech_posts_ssml_with_the_full_voice_id_and_style():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = request.content.decode()
        return httpx2.Response(200, content=_wav(1.2))

    result = _speech(handler).synthesize(
        text="Chill vibes & <ages>", voice="en-US-Ethan", instructions="ignored", style="excited"
    )
    assert seen["url"] == "https://res-1.cognitiveservices.azure.com/tts/cognitiveservices/v1"
    assert seen["headers"]["Ocp-Apim-Subscription-Key"] == "sk"
    assert seen["headers"]["Content-Type"] == "application/ssml+xml"
    assert seen["headers"]["X-Microsoft-OutputFormat"] == "riff-24khz-16bit-mono-pcm"
    body = seen["body"]
    assert 'xml:lang="en-US"' in body
    assert '<voice name="en-US-Ethan:MAI-Voice-2.1">' in body
    assert (
        '<mstts:express-as style="excited">Chill vibes &amp; &lt;ages&gt;</mstts:express-as>'
        in body
    )
    assert result.seconds == pytest.approx(1.2, abs=0.01)
    assert (result.provider, result.model) == ("azure_speech", "MAI-Voice-2.1")
    assert result.usage == {"characters": len("Chill vibes & <ages>")}


def test_speech_without_a_style_speaks_plainly_and_regional_hosts_use_the_short_path():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = request.content.decode()
        return httpx2.Response(200, content=_wav(0.5))

    _speech(handler, endpoint="https://eastus.tts.speech.microsoft.com").synthesize(
        text="Hi", voice="hi-IN-Kavya", instructions="", style=""
    )
    assert seen["url"] == "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1"
    assert "express-as" not in seen["body"] and 'xml:lang="hi-IN"' in seen["body"]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ProviderRejected),
        (401, ProviderRejected),
        (404, ProviderRejected),
        (429, ProviderBusy),
        (502, ProviderBusy),
    ],
)
def test_speech_error_mapping(status, error):
    tts = _speech(lambda request: httpx2.Response(status, text="nope"))
    with pytest.raises(error):
        tts.synthesize(text="hi", voice="en-US-Ethan", instructions="", style="")


def test_live_provider_picks_the_backend_from_the_deployment(monkeypatch):
    monkeypatch.setenv("MEDIA_PROVIDER", "live")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT_TTS", "https://res-1.cognitiveservices.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_API_KEY_TTS", "k")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_TTS", "en-US-Ethan:MAI-Voice-2.1")
    assert isinstance(get_tts_provider(), AzureSpeechTTS)
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT_TTS", "gpt-4o-mini-tts")
    assert isinstance(get_tts_provider(), AzureTTS)
