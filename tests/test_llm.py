import json
from datetime import datetime, timezone
from decimal import Decimal

from radar.llm import ModelConfig, OpenAIEvaluator, TokenPrice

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


def test_role_model_falls_back_to_radar_model(tmp_path):
    assert _adapter(tmp_path, None).config.model_for("chief") == "configured-model"


def test_role_model_uses_config(tmp_path):
    sent = []
    evaluator = _adapter(
        tmp_path,
        lambda payload, _: (
            sent.append(payload) or _respond('{"verdicts":[]}')(None, None)
        ),
    )
    evaluator.config.models["judge"] = "judge-model"
    evaluator.config.prices["judge-model"] = TokenPrice(input=2, output=3)
    assert evaluator.judge([]) == []
    assert sent[0]["model"] == "judge-model"
    assert evaluator.budget_state().estimated_usd == Decimal("0.00005")


def test_unknown_price_raises_before_call(tmp_path):
    import pytest

    from radar.llm import ModelError

    evaluator = _adapter(tmp_path, lambda *_: pytest.fail("unpriced request"))
    evaluator.config.models["judge"] = "unpriced"
    with pytest.raises(ModelError, match="price_unknown"):
        evaluator.judge([])
    assert evaluator.budget_state().calls == 0


def test_lane_caps_block_weekly_after_three(tmp_path):
    from datetime import timedelta

    evaluator = _adapter(tmp_path, None)
    for _ in range(3):
        assert evaluator.reserve_editorial(1, 1, lane="weekly") is not None
    tomorrow = OpenAIEvaluator(
        evaluator.config, "fake-key", tmp_path, NOW + timedelta(days=1)
    )
    assert tomorrow.reserve_editorial(1, 1, lane="weekly") is None
    assert tomorrow.reserve_editorial(1, 1) is not None


def test_budget_state_reads_old_file(tmp_path):
    evaluator = _adapter(tmp_path, None)
    evaluator.path.parent.mkdir()
    evaluator.path.write_text(json.dumps({"date": evaluator.day, "editorial_calls": 4}))
    state = evaluator.budget_state()
    assert (state.editorial_calls, state.weekly_calls, state.monthly_calls) == (4, 0, 0)


def test_lane_caps_reset_on_week_and_month_boundaries(tmp_path):
    from datetime import UTC

    def evaluator(year, month, day):
        config = _adapter(tmp_path, None).config
        return OpenAIEvaluator(
            config, "fake-key", tmp_path, datetime(year, month, day, tzinfo=UTC)
        )

    sunday = evaluator(2026, 11, 29)
    for _ in range(3):
        assert sunday.reserve_editorial(1, 1, lane="weekly") is not None
    for _ in range(2):
        assert sunday.reserve_editorial(1, 1, lane="monthly") is not None

    monday = evaluator(2026, 11, 30)
    assert monday.reserve_editorial(1, 1, lane="monthly") is None
    assert monday.reserve_editorial(1, 1, lane="weekly") is not None

    december = evaluator(2026, 12, 1)
    assert december.budget_state().weekly_calls == 1
    assert december.reserve_editorial(1, 1, lane="monthly") is not None


def test_judge_returns_a_short_answer_so_the_caller_can_split(tmp_path):
    evaluator = _adapter(tmp_path, _respond('{"verdicts":["supported"]}'))
    assert evaluator.judge([{}, {}]) == ["supported"]
    assert evaluator.last_failure == "schema_error"
