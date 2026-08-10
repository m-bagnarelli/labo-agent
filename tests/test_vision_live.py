"""Live vision smoke test: the synthetic order (tests/fixtures/sample_order.png,
fully fictional) goes through the real Anthropic API and the real
OrderExtraction schema. Skipped unless ANTHROPIC_API_KEY is set — this test
spends real tokens and is run deliberately, never in CI:

    ANTHROPIC_API_KEY=... .venv/bin/python -m pytest tests/test_vision_live.py -v

Assertions are deliberately tolerant (the model's output is not byte-exact):
they check the skeleton of the extraction, not its exact wording.
"""

import os
from pathlib import Path

import pytest

from app.providers.llm import LLMProvider

pytestmark = pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="live vision test: set ANTHROPIC_API_KEY to run",
)

FIXTURE = Path(__file__).parent / "fixtures" / "sample_order.png"


async def test_synthetic_order_extracts_expected_skeleton():
    provider = LLMProvider(
        api_key=os.environ["ANTHROPIC_API_KEY"],
        vision_model=os.environ.get("VISION_MODEL", "claude-sonnet-4-5"),
    )

    extraction = await provider.extract_order(FIXTURE.read_bytes(), "image/png")

    assert extraction.is_medical_order is True
    assert "PÉREZ" in (extraction.patient_full_name or "").upper()
    assert "30123456" in (extraction.document_number or "").replace(".", "").replace(" ", "")
    assert "OSDE" in (extraction.insurer_name or "").upper()
    assert len(extraction.practices) >= 3
    names = " ".join(p.name.lower() for p in extraction.practices)
    assert "glucemia" in names and "hemograma" in names
