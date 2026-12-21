"""Voiceover TTS (M4): Azure OpenAI speech deployments and Azure Speech voices (MAI-Voice).

Azure Speech: POST SSML to {custom domain}/tts/cognitiveservices/v1 (or
{region}.tts.speech.microsoft.com/cognitiveservices/v1), key in `Ocp-Apim-Subscription-Key`,
voice `<id>:<model>` (e.g. en-US-Ethan:MAI-Voice-2.1), style via `mstts:express-as`.

Azure OpenAI (gpt-4o-mini-tts):

POST {resource}/openai/v1/audio/speech, JSON {model: <deployment>, input, voice, instructions,
response_format: "wav"}; the body is the audio. Auth: `api-key` header. Streamed WAVs can carry
placeholder chunk sizes, so the audio is re-written as a clean WAV and measured from its frames.
"""

import io
import wave
from xml.sax.saxutils import escape, quoteattr

import httpx2
from adgen_shared.providers import azure_model_from_env, speech_base_url, tts_spec

from workers.llm.azure import resource_root
from workers.llm.base import ContentFiltered, ProviderRejected
from workers.media.base import ProviderBusy, SpeechResult


def normalise_wav(data: bytes) -> tuple[bytes, float]:
    """A WAV with correct headers, and its length in seconds."""
    try:
        with wave.open(io.BytesIO(data)) as src:
            params = src.getparams()
            frames = src.readframes(src.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ProviderRejected("The speech service returned unreadable audio") from exc
    frame_size = params.sampwidth * params.nchannels
    frames = frames[: len(frames) - len(frames) % frame_size]
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setnchannels(params.nchannels)
        dst.setsampwidth(params.sampwidth)
        dst.setframerate(params.framerate)
        dst.writeframes(frames)
    return out.getvalue(), len(frames) / frame_size / params.framerate


class AzureTTS:
    name = "azure_openai"

    def __init__(self, *, endpoint: str, api_key: str, deployment: str, http_client=None):
        if not (endpoint and api_key and deployment):
            raise ProviderRejected(
                "Azure endpoint, key and AZURE_OPENAI_DEPLOYMENT_TTS must be set for voiceover"
            )
        self.model = deployment
        self._url = f"{resource_root(endpoint)}/openai/v1/audio/speech"
        self._headers = {"api-key": api_key}
        self._http = http_client or httpx2.Client(timeout=120)

    @classmethod
    def from_env(cls) -> "AzureTTS":
        cfg = azure_model_from_env("tts")
        return cls(endpoint=cfg.endpoint, api_key=cfg.api_key, deployment=cfg.deployment)

    def synthesize(
        self, *, text: str, voice: str, instructions: str, style: str = ""
    ) -> SpeechResult:
        body = {"model": self.model, "input": text, "voice": voice, "response_format": "wav"}
        if instructions.strip():
            body["instructions"] = instructions.strip()
        try:
            response = self._http.post(self._url, headers=self._headers, json=body)
        except httpx2.TransportError as exc:
            raise ProviderBusy(f"Azure speech service unreachable: {exc}") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderBusy(f"Azure speech service busy ({response.status_code})")
        if response.status_code >= 400:
            code, detail = _error(response)
            if code == "content_filter":
                raise ContentFiltered(
                    f"The voiceover line was blocked by content filters: {detail}"
                )
            raise ProviderRejected(
                f"The speech service rejected the request ({response.status_code}): {detail}"
            )
        wav, seconds = normalise_wav(response.content)
        return SpeechResult(wav, seconds, self.name, self.model, {"characters": len(text)})


class AzureSpeechTTS:
    name = "azure_speech"
    OUTPUT_FORMAT = "riff-24khz-16bit-mono-pcm"

    def __init__(self, *, endpoint: str, api_key: str, model: str, http_client=None):
        if not (endpoint and api_key and model):
            raise ProviderRejected(
                "AZURE_OPENAI_ENDPOINT_TTS, AZURE_OPENAI_API_KEY_TTS and "
                "AZURE_OPENAI_DEPLOYMENT_TTS (voice:model) must be set for voiceover"
            )
        self.model = model
        try:
            self._url = f"{speech_base_url(endpoint)}/v1"
        except ValueError as exc:
            raise ProviderRejected(str(exc)) from exc
        self._headers = {
            "Ocp-Apim-Subscription-Key": api_key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": self.OUTPUT_FORMAT,
            "User-Agent": "adgen",
        }
        self._http = http_client or httpx2.Client(timeout=120)

    @classmethod
    def from_env(cls) -> "AzureSpeechTTS":
        cfg = azure_model_from_env("tts")
        spec = tts_spec(cfg.deployment)
        return cls(endpoint=cfg.endpoint, api_key=cfg.api_key, model=spec.model)

    def ssml(self, text: str, voice: str, style: str) -> str:
        locale = "-".join(voice.split("-")[:2]) or "en-US"
        spoken = escape(" ".join(text.split()))
        if style and style != "neutral":
            spoken = f"<mstts:express-as style={quoteattr(style)}>{spoken}</mstts:express-as>"
        return (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xmlns:mstts="http://www.w3.org/2001/mstts" xml:lang={quoteattr(locale)}>'
            f"<voice name={quoteattr(f'{voice}:{self.model}')}>{spoken}</voice></speak>"
        )

    def synthesize(
        self, *, text: str, voice: str, instructions: str, style: str = ""
    ) -> SpeechResult:
        body = self.ssml(text, voice, style).encode()
        try:
            response = self._http.post(self._url, headers=self._headers, content=body)
        except httpx2.TransportError as exc:
            raise ProviderBusy(f"Azure Speech unreachable: {exc}") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderBusy(f"Azure Speech busy ({response.status_code})")
        if response.status_code >= 400:
            detail = response.text[:300] or response.reason_phrase or "no details"
            raise ProviderRejected(
                f"The speech service rejected the request ({response.status_code}): {detail}"
            )
        wav, seconds = normalise_wav(response.content)
        return SpeechResult(wav, seconds, self.name, self.model, {"characters": len(text)})


def _error(response: httpx2.Response) -> tuple[str, str]:
    try:
        error = response.json().get("error", {})
    except ValueError:
        return "", response.text[:300] or "no details"
    if not isinstance(error, dict):
        return "", str(error)
    return str(error.get("code") or ""), str(error.get("message") or "no details")
