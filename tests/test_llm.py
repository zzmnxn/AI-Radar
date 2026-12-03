import json
from datetime import datetime, timezone
from decimal import Decimal

from radar.llm import ModelConfig, OpenAIEvaluator

NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)


def _adapter(tmp_path, post):
    config = ModelConfig(
        model="configured-model",
        daily_budget_usd=Decimal("1"),
        input_usd_per_million=Decimal("1"),
        output_usd_per_million=Decimal("1"),
    )
    return OpenAIEvaluator(config, "fake-key", tmp_path, NOW, post=post)


def _respond(text):
    return lambda payload, key: {
        "status": "completed",
        "usage": {"input_tokens": 10, "output_tokens": 10},
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": text}]}
        ],
    }


def test_http_status_classification():
    from radar.llm import _status_failure

    assert _status_failure(401) == "api_error"
    assert _status_failure(403) == "api_error"
    assert _status_failure(429) == "api_error"
    assert _status_failure(500) == "api_error"
    assert _status_failure(400) == "schema_error"


def test_concepts_extracts_names_for_numbered_titles_in_one_call(tmp_path):
    sent = []
    rows = [
        ("e1", "Context engineering for agents"),
        ("e2", "Weekly news"),
        ("e3", "Context engineering in practice"),
    ]
    body = json.dumps(
        {"concepts": [{"name": "Context Engineering", "items": [1, 3, 99]}]}
    )

    def post(payload, key):
        sent.append(payload)
        return _respond(body)(payload, key)

    found = _adapter(tmp_path, post).concepts(rows)
    assert len(sent) == 1
    assert "1. Context engineering for agents" in sent[0]["input"]
    assert found == {"e1": ["context engineering"], "e3": ["context engineering"]}


def test_concepts_failure_returns_nothing(tmp_path):
    def post(payload, key):
        return _respond("not json")(payload, key)

    assert _adapter(tmp_path, post).concepts([("e1", "A title")]) == {}


def test_concepts_split_a_busy_day_into_capped_batches(tmp_path):
    from radar.llm import CONCEPT_BATCHES, CONCEPT_TITLES

    sent = []
    rows = [(f"e{i}", f"Title {i}") for i in range(CONCEPT_TITLES * 6)]
    body = json.dumps({"concepts": [{"name": "Agent Memory", "items": [1]}]})

    def post(payload, key):
        sent.append(payload)
        return _respond(body)(payload, key)

    found = _adapter(tmp_path, post).concepts(rows)
    assert len(sent) == CONCEPT_BATCHES
    assert f"1. Title {CONCEPT_TITLES}" in sent[1]["input"]
    assert set(found) == {f"e{CONCEPT_TITLES * n}" for n in range(CONCEPT_BATCHES)}


def test_headline_is_capped_at_30_characters():
    from pathlib import Path

    import pytest
    from pydantic import ValidationError

    from radar.llm import Headline

    assert Headline(headline_ko="가" * 30).headline_ko == "가" * 30
    with pytest.raises(ValidationError):
        Headline(headline_ko="가" * 31)
    assert "30자" in Path("prompts/headline.md").read_text(encoding="utf-8")


