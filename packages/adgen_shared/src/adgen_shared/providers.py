"""AI provider configuration. Deployment names/model ids come from the environment, never code.

- Azure AI Foundry: every call except video. Models can live in different Foundry projects or
  regions (e.g. TTS is only offered in some regions), so each model role has its own endpoint, key
  and deployment: AZURE_OPENAI_{ENDPOINT,API_KEY,DEPLOYMENT}_<ROLE>. Endpoint and key fall back
  to the shared AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_API_KEY when a role doesn't set its own.
- OpenRouter: video generation only.
"""

import os
from dataclasses import dataclass

AZURE_ROLES = ("LLM", "VISION", "IMAGE", "TTS", "TRANSCRIBE")


@dataclass(frozen=True)
class AzureModelConfig:
    endpoint: str
    api_key: str
    deployment: str


@dataclass(frozen=True)
class OpenRouterVideoConfig:
    api_key: str
    model: str


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def azure_model_from_env(role: str) -> AzureModelConfig:
    """The endpoint, key and deployment for one model role (llm, vision, image, tts, transcribe)."""
    role = role.upper()
    if role not in AZURE_ROLES:
        raise ValueError(f"Unknown Azure model role {role!r}; expected one of {AZURE_ROLES}")
    return AzureModelConfig(
        endpoint=_env(f"AZURE_OPENAI_ENDPOINT_{role}") or _env("AZURE_OPENAI_ENDPOINT"),
        api_key=_env(f"AZURE_OPENAI_API_KEY_{role}") or _env("AZURE_OPENAI_API_KEY"),
        deployment=_env(f"AZURE_OPENAI_DEPLOYMENT_{role}"),
    )


def openrouter_video_from_env() -> OpenRouterVideoConfig:
    return OpenRouterVideoConfig(
        api_key=os.environ.get("OPENROUTER_API_KEY", ""),
        model=os.environ.get("OPENROUTER_VIDEO_MODEL", ""),
    )


OPENAI_DEFAULT_VOICE = "coral"


@dataclass(frozen=True)
class TTSSpec:
    """How AZURE_OPENAI_DEPLOYMENT_TTS is read.

    - `voice:model` (e.g. `en-US-Ethan:MAI-Voice-2.1`) is an Azure Speech voice: SSML over the
      Speech REST API; the part before the colon is the default voice.
    - Anything else is an OpenAI speech deployment (gpt-4o-mini-tts) on the /audio/speech route.
    """

    backend: str  # "speech" | "openai"
    model: str
    default_voice: str

    def voice_name(self, voice: str) -> str:
        return f"{voice}:{self.model}" if self.backend == "speech" else voice


def speech_base_url(endpoint: str) -> str:
    """Azure Speech REST base: custom domains serve TTS under /tts, regional hosts don't."""
    from urllib.parse import urlsplit

    parts = urlsplit(endpoint.strip())
    if not (parts.scheme and parts.netloc):
        raise ValueError(f"AZURE_OPENAI_ENDPOINT_TTS is not a URL: {endpoint!r}")
    regional = parts.netloc.endswith(".tts.speech.microsoft.com")
    return f"{parts.scheme}://{parts.netloc}{'' if regional else '/tts'}/cognitiveservices"


def tts_spec(deployment: str) -> TTSSpec:
    deployment = deployment.strip()
    if ":" in deployment:
        voice, model = deployment.split(":", 1)
        return TTSSpec("speech", model.strip(), voice.strip())
    return TTSSpec("openai", deployment, OPENAI_DEFAULT_VOICE)
