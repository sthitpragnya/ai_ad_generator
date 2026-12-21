"""Voice choices for the configured TTS (M4).

- Azure Speech (`AZURE_OPENAI_DEPLOYMENT_TTS=voice:model`, e.g. MAI-Voice-2.1): the resource's own
  voice list (free GET .../voices/list), filtered to that model, with each voice's styles. Cached.
- OpenAI speech deployments and the offline fake: the fixed gpt-4o-mini-tts voices.
"""

import logging
import os

import httpx2
from adgen_shared.providers import TTSSpec, azure_model_from_env, speech_base_url, tts_spec
from adgen_shared.timeline import VOICES
from django.core.cache import cache

log = logging.getLogger(__name__)
CACHE_SECONDS = 24 * 3600
FAILURE_CACHE_SECONDS = 60


def backend() -> tuple[str, TTSSpec]:
    """("fake" | "openai" | "speech", spec). Fake mode never touches the network."""
    spec = tts_spec(azure_model_from_env("tts").deployment)
    if os.environ.get("MEDIA_PROVIDER", "fake").lower() != "live":
        return "fake", tts_spec("")
    return spec.backend, spec


def _cache_key(spec: TTSSpec) -> str:
    return f"tts-voices:{azure_model_from_env('tts').endpoint}:{spec.model}"


def clear_cache() -> None:
    _, spec = backend()
    cache.delete(_cache_key(spec))


def _fetch_voice_list() -> list[dict]:
    cfg = azure_model_from_env("tts")
    response = httpx2.get(
        f"{speech_base_url(cfg.endpoint)}/voices/list",
        headers={"Ocp-Apim-Subscription-Key": cfg.api_key},
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


def options() -> list[dict]:
    """[{id, label, styles}] for the voice picker."""
    kind, spec = backend()
    if kind != "speech":
        return [{"id": v, "label": v.title(), "styles": []} for v in VOICES]
    key = _cache_key(spec)
    cached = cache.get(key)
    if cached is not None:
        return cached
    suffix = f":{spec.model}"
    try:
        listed = [v for v in _fetch_voice_list() if v.get("ShortName", "").endswith(suffix)]
    except (httpx2.HTTPError, ValueError):
        log.warning("Could not list Azure Speech voices", exc_info=True)
        fallback = [{"id": spec.default_voice, "label": spec.default_voice, "styles": []}]
        cache.set(key, fallback, FAILURE_CACHE_SECONDS)
        return fallback
    home = "-".join(spec.default_voice.split("-")[:2])
    voices = sorted(
        (
            {
                "id": v["ShortName"][: -len(suffix)],
                "label": f"{_name(v, spec)} · "
                f"{v.get('LocaleName') or v.get('Locale', '')} · {v.get('Gender', '')}".strip(" ·"),
                "styles": list(v.get("StyleList") or []),
                "locale": v.get("Locale", ""),
            }
            for v in listed
        ),
        key=lambda v: (v["locale"] != home, v["locale"], v["id"]),
    )
    result = [{k: v[k] for k in ("id", "label", "styles")} for v in voices] or [
        {"id": spec.default_voice, "label": spec.default_voice, "styles": []}
    ]
    cache.set(key, result, CACHE_SECONDS)
    return result


def _name(voice: dict, spec: TTSSpec) -> str:
    """'Arjun MAI-Voice-2.1' -> 'Arjun' (Azure repeats the model in display names)."""
    name = voice.get("DisplayName") or voice["ShortName"].split(":")[0]
    return name.replace(spec.model, "").strip()


def default_voice() -> str:
    return backend()[1].default_voice


def resolve(voice: str, style: str, choices: list[dict] | None = None) -> tuple[str, str]:
    """A voice/style valid for the current setup (stale choices fall back to the default)."""
    choices = choices if choices is not None else options()
    by_id = {c["id"]: c for c in choices}
    if voice not in by_id:
        voice = default_voice() if default_voice() in by_id else choices[0]["id"]
    if style not in by_id[voice]["styles"]:
        style = ""
    return voice, style


def model() -> str:
    """The model id voice lines are cached under (matches the worker's TTS provider)."""
    kind, spec = backend()
    return "fake-tts" if kind == "fake" else spec.model
