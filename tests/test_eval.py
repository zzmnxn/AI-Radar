import json
import os
from datetime import datetime, timezone

import pytest

from radar import ingest_store
from radar.llm import ModelConfig, OpenAIEvaluator


@pytest.fixture
def db():
    if "RADAR_TEST_DATABASE_URL" not in os.environ:
        pytest.skip("requires disposable PostgreSQL")
    import psycopg

    with psycopg.connect(os.environ["RADAR_TEST_DATABASE_URL"]) as conn:
        conn.execute("CREATE SCHEMA radar_eval_test")
        conn.execute("SET LOCAL search_path TO radar_eval_test")
        ingest_store.migrate(conn)
        yield conn
        conn.rollback()


def adapter(path, post):
    config = ModelConfig(
        model="fixture",
        daily_budget_usd=1,
        input_usd_per_million=1,
        output_usd_per_million=1,
    )
    return OpenAIEvaluator(
        config,
        "",
        path,
        datetime.now(timezone.utc),
        post=post,
        budget_path=path / "experiment.json",
    )


def response(payload, key):
    return {
        "status": "completed",
        "usage": {"input_tokens": 20, "output_tokens": 10},
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": json.dumps({"drop": [], "must_read": [1]}),
                    }
                ],
            }
        ],
    }


def test_experiment_cache_and_caps(db, tmp_path):
    from radar.experiment import replay

    rows = [("a", "Example")]
    results = []
    for i in range(2):
        evaluator = adapter(
            tmp_path / str(i),
            response if i == 0 else lambda *_: pytest.fail("cache miss"),
        )
        results.append(
            replay(
                db,
                evaluator,
                rows,
                split="dev",
                variant="baseline",
                label="",
                summarize=lambda predictions: dict(count=len(predictions)),
            )
        )
    assert [r["calls"] for r in results] == [1, 0]
    assert results[1]["cost_usd"] == 0
    assert not list(tmp_path.rglob("llm-budget.json"))
    db.execute("UPDATE experiment_run SET cost_usd=5 WHERE calls=1")
    result = replay(
        db,
        adapter(tmp_path / "cap", lambda *_: pytest.fail("over cap")),
        [("b", "Other")],
        split="dev",
        variant="baseline",
        label="",
        summarize=lambda p: dict(count=len(p)),
    )
    assert result["status"] == "capped" and result["metrics"] == {"count": 0}


def test_replay_metrics_with_missing_and_unknown(db, tmp_path):
    from radar.evaluate_gold import evaluate, metrics

    rows = [
        dict(
            case_id=str(i),
            title="Synthetic",
            description="",
            label=label,
            source_kind="fixture",
            origin="retro",
        )
        for i, label in enumerate(["must", "skip", "unknown"])
    ]
    result = evaluate(
        db, adapter(tmp_path, response), rows, "dev", "baseline", "fixture"
    )
    scores = result["metrics"]["overall"]
    assert scores["precision"] == 0.5 and scores["must_recall"] == 1
    assert scores["interruption_rate"] == 1 and scores["f1"] == pytest.approx(2 / 3)
    assert metrics(rows, {})["coverage"] == 0
    assert metrics(rows[2:], {})["coverage"] is None
    assert result["metrics"]["by_origin"]["retro"] == scores


def test_stage_usage_and_screen_records(db, tmp_path):
    from radar.ingest_store import record_run_usage

    evaluator = adapter(tmp_path, response)
    evaluator.screen([("a", "first"), ("b", "second")])
    assert record_run_usage(db, "run", evaluator.usage_by_stage, evaluator.verdicts)
    assert db.execute(
        "SELECT stage,calls,input_tokens,output_tokens,cost_usd FROM run_stage_usage"
    ).fetchone() == ("screen", 1, 20, 10, evaluator.budget_state().estimated_usd)
    assert db.execute(
        "SELECT event_id,verdict FROM screen_verdict ORDER BY event_id"
    ).fetchall() == [("a", "must_read"), ("b", "keep")]
    assert not record_run_usage(
        None, "run", evaluator.usage_by_stage, evaluator.verdicts
    )
