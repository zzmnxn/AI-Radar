from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from radar.editorial import sdk
from radar.llm import ModelConfig, OpenAIEvaluator

NOW = datetime(2026, 12, 3, tzinfo=UTC)


class Answer(BaseModel):
    selected: list[str]


def _evaluator(tmp_path, *, max_calls=20, budget="10"):
    return OpenAIEvaluator(
        ModelConfig(
            model="fixture-model",
            daily_budget_usd=Decimal(budget),
            input_usd_per_million=Decimal(1),
            output_usd_per_million=Decimal(2),
            max_calls=max_calls,
        ),
        "test-key",
        tmp_path,
        NOW,
    )


def _result(selected=("card-1",), input_tokens=50, output_tokens=20):
    return SimpleNamespace(
        final_output={"selected": list(selected)},
        context_wrapper=SimpleNamespace(
            usage=SimpleNamespace(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        ),
    )


def test_sdk_call_validates_output_and_uses_shared_ledger(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path)
    calls = []

    def run(*args, **kwargs):
        calls.append(args)
        return _result()

    monkeypatch.setattr(sdk, "_run_sdk", run)
    answer = sdk.call_agent(
        evaluator,
        "curator",
        "Choose cards.",
        {"cards": ["card-1"]},
        Answer,
    )

    assert answer == Answer(selected=["card-1"])
    assert calls[0][1:4] == ("curator", "Choose cards.", {"cards": ["card-1"]})
    budget = evaluator.budget_state()
    assert (budget.calls, budget.editorial_calls) == (1, 1)
    assert (budget.input_tokens, budget.output_tokens) == (50, 20)
    assert evaluator.usage_by_stage["editorial_curator"]["calls"] == 1


def test_sdk_call_cap_is_seven_across_evaluator_restarts(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        sdk,
        "_run_sdk",
        lambda *args, **kwargs: calls.append(args) or _result(),
    )
    for _ in range(7):
        assert (
            sdk.call_agent(
                _evaluator(tmp_path), "editor", "Write.", {"card": "card-1"}, Answer
            )
            is not None
        )
    blocked = sdk.call_agent(
        _evaluator(tmp_path), "editor", "Write.", {"card": "card-1"}, Answer
    )
    assert blocked is None
    assert len(calls) == 7
    assert _evaluator(tmp_path).budget_state().editorial_calls == 7


def test_sdk_input_limit_does_not_reserve_or_call(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path)
    monkeypatch.setattr(sdk, "_run_sdk", lambda *_, **kwargs: AssertionError("called"))
    assert (
        sdk.call_agent(
            evaluator,
            "editor",
            "Write.",
            {"body": "가" * (sdk.EDITORIAL_MAX_INPUT_TOKENS * 3)},
            Answer,
        )
        is None
    )
    assert not evaluator.path.exists()
    assert evaluator.last_error.startswith("input_too_large:")


def test_sdk_failure_keeps_the_reserved_call(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path)
    monkeypatch.setattr(
        sdk, "_run_sdk", lambda *_, **kwargs: (_ for _ in ()).throw(OSError())
    )
    assert (
        sdk.call_agent(evaluator, "curator", "Choose.", {"cards": []}, Answer) is None
    )
    budget = evaluator.budget_state()
    assert (budget.calls, budget.editorial_calls) == (1, 1)
    assert evaluator.last_failure == "api_error"


@pytest.mark.parametrize(
    ("error_name", "expected"),
    [
        ("ModelRefusalError", "refusal"),
        ("ModelTimeoutError", "timeout"),
        ("APITimeoutError", "timeout"),
        ("RateLimitError", "rate_limited"),
        ("ModelBehaviorError", "schema_invalid"),
    ],
)
def test_sdk_failure_codes_are_safe_for_shadow_reports(
    tmp_path, monkeypatch, error_name, expected
):
    evaluator = _evaluator(tmp_path)
    error = type(error_name, (Exception,), {})()
    monkeypatch.setattr(
        sdk, "_run_sdk", lambda *_, **kwargs: (_ for _ in ()).throw(error)
    )
    assert (
        sdk.call_agent(evaluator, "curator", "Choose.", {"cards": []}, Answer) is None
    )
    assert evaluator.last_failure == expected


def test_sdk_empty_and_invalid_outputs_have_distinct_codes(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path)
    monkeypatch.setattr(
        sdk,
        "_run_sdk",
        lambda *_, **kwargs: SimpleNamespace(
            final_output=None, context_wrapper=SimpleNamespace(usage=None)
        ),
    )
    assert (
        sdk.call_agent(evaluator, "curator", "Choose.", {"cards": []}, Answer) is None
    )
    assert evaluator.last_failure == "empty_output"

    evaluator = _evaluator(tmp_path / "invalid")
    monkeypatch.setattr(
        sdk,
        "_run_sdk",
        lambda *_, **kwargs: SimpleNamespace(
            final_output={}, context_wrapper=SimpleNamespace(usage=None)
        ),
    )
    assert (
        sdk.call_agent(evaluator, "curator", "Choose.", {"cards": []}, Answer) is None
    )
    assert evaluator.last_failure == "schema_invalid"


def test_sdk_uses_strict_agent_schema_for_curator_and_editor():
    pytest.importorskip("agents")
    from radar.editorial.curate import ChiefDaily, EditorStories

    for output_type in (ChiefDaily, EditorStories):
        wire_schema = sdk._editorial_output_schema(output_type).json_schema()
        # Pydantic emits nested oneOf for Editorial's discriminated content union.
        # The SDK and local sanitizer rewrite it to the Structured Outputs supported
        # anyOf form before the provider receives it.
        assert "oneOf" not in str(wire_schema)
        assert "discriminator" not in str(wire_schema)
        assert "uniqueItems" not in str(wire_schema)


def test_over_budget_skips_call(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path, budget="0.003")
    monkeypatch.setattr(
        sdk, "_run_sdk", lambda *_, **kwargs: pytest.fail("unreserved call")
    )
    assert sdk.call_agent(evaluator, "editor", "Write.", {"cards": []}, Answer) is None
    assert evaluator.last_failure == "budget"
    assert not evaluator.path.exists()


def test_role_model_is_sent_and_used_for_settlement(tmp_path, monkeypatch):
    from radar.llm import TokenPrice

    evaluator = _evaluator(tmp_path)
    evaluator.config.models["chief"] = "chief-model"
    evaluator.config.prices["chief-model"] = TokenPrice(input=3, output=5)

    def run(*args, model, max_output_tokens):
        assert max_output_tokens == sdk.CHIEF_MAX_OUTPUT_TOKENS
        assert model == "chief-model"
        return _result()

    monkeypatch.setattr(sdk, "_run_sdk", run)
    assert sdk.call_agent(evaluator, "curator", "Choose.", {}, Answer)
    assert evaluator.budget_state().estimated_usd == Decimal("0.00025")


def test_unknown_chief_price_skips_sdk(tmp_path, monkeypatch):
    evaluator = _evaluator(tmp_path)
    evaluator.config.models["chief"] = "unpriced"
    monkeypatch.setattr(sdk, "_run_sdk", lambda *a, **kw: pytest.fail("unpriced call"))
    assert sdk.call_agent(evaluator, "curator", "Choose.", {}, Answer) is None
    assert evaluator.last_failure == "price_unknown"
    assert evaluator.budget_state().calls == 0
