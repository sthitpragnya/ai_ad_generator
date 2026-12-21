import pytest
from adgen_shared.providers import AZURE_ROLES, azure_model_from_env


@pytest.fixture
def azure_env(monkeypatch):
    for name in ("ENDPOINT", "API_KEY"):
        monkeypatch.setenv(f"AZURE_OPENAI_{name}", f"shared-{name.lower()}")
        for role in AZURE_ROLES:
            monkeypatch.delenv(f"AZURE_OPENAI_{name}_{role}", raising=False)
    for role in AZURE_ROLES:
        monkeypatch.setenv(f"AZURE_OPENAI_DEPLOYMENT_{role}", f"{role.lower()}-model")
    return monkeypatch


def test_each_model_falls_back_to_the_shared_endpoint_and_key(azure_env):
    cfg = azure_model_from_env("llm")
    assert (cfg.endpoint, cfg.api_key, cfg.deployment) == (
        "shared-endpoint",
        "shared-api_key",
        "llm-model",
    )


def test_a_model_in_another_project_uses_its_own_endpoint_and_key(azure_env):
    azure_env.setenv("AZURE_OPENAI_ENDPOINT_TTS", "https://other.services.ai.azure.com")
    azure_env.setenv("AZURE_OPENAI_API_KEY_TTS", "tts-key")
    tts = azure_model_from_env("tts")
    assert (tts.endpoint, tts.api_key, tts.deployment) == (
        "https://other.services.ai.azure.com",
        "tts-key",
        "tts-model",
    )
    assert azure_model_from_env("image").endpoint == "shared-endpoint"


def test_blank_overrides_count_as_unset(azure_env):
    azure_env.setenv("AZURE_OPENAI_ENDPOINT_VISION", "  ")
    assert azure_model_from_env("vision").endpoint == "shared-endpoint"


def test_unknown_role_is_an_error():
    with pytest.raises(ValueError):
        azure_model_from_env("music")


def test_tts_spec_reads_azure_speech_voice_ids():
    from adgen_shared.providers import tts_spec

    spec = tts_spec("en-US-Ethan:MAI-Voice-2.1")
    assert (spec.backend, spec.model, spec.default_voice) == (
        "speech",
        "MAI-Voice-2.1",
        "en-US-Ethan",
    )
    assert spec.voice_name("hi-IN-Kavya") == "hi-IN-Kavya:MAI-Voice-2.1"


def test_tts_spec_plain_deployment_is_openai_speech():
    from adgen_shared.providers import tts_spec

    spec = tts_spec("gpt-4o-mini-tts")
    assert (spec.backend, spec.model, spec.default_voice) == ("openai", "gpt-4o-mini-tts", "coral")
    assert spec.voice_name("onyx") == "onyx"
