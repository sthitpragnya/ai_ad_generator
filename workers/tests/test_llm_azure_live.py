"""Opt-in live smoke test against the real Azure OpenAI deployment (spends a few tokens).

Run with: uv run pytest -m azure workers/tests/test_llm_azure_live.py
Skipped automatically when AZURE_OPENAI_* credentials are not configured.
"""

import pytest
from adgen_shared.providers import azure_model_from_env
from adgen_shared.studio import ConceptSetDraft, concept_set_from_llm

from workers.llm import prompts
from workers.llm.azure import AzureOpenAILLM
from workers.llm.base import complete_validated

pytestmark = [
    pytest.mark.azure,
    pytest.mark.skipif(
        not all(vars(azure_model_from_env("llm")).values()),
        reason="Azure OpenAI credentials not configured",
    ),
]


def test_live_concepts_call_returns_valid_concepts_and_reports_usage():
    p = prompts.concepts_prompt(
        brief={"objective": "Launch a zero-sugar summer cola", "duration_seconds": 20},
        brand_kit={"claims": ["Zero sugar"], "tone_notes": "Bold, playful"},
        assets=[],
    )

    result = complete_validated(
        AzureOpenAILLM.from_env(),
        system=p.system,
        user=p.user,
        schema=ConceptSetDraft,
        validate=concept_set_from_llm,
    )

    assert 3 <= len(result.output.concepts) <= 5
    assert result.usage.prompt_tokens > 0 and result.usage.completion_tokens > 0
