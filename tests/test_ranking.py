import json

import pytest

from radar.ranking import example_rows, rank_batch, verdict
from test_eval import adapter


def test_examples_use_only_development_and_exclude_candidates():
    def item(key, label, split="dev", title=None):
        return dict(case_id=key, label=label, split=split, title=title or key)

    rows = [
        item("a", "must"),
        item("b", "must"),
        item("c", "useful", title="Same title"),
        item("d", "useful"),
        item("e", "skip", "holdout"),
        item("f", "unknown"),
        item("g", "skip"),
    ]
    assert example_rows(
        rows, [("a", "A", "official"), ("other", "Same title", "community")]
    ) == [
        ("b", "must"),
        ("d", "useful"),
        ("g", "skip"),
    ]


def test_rank_batch_rescores_only_borderline_and_averages(tmp_path):
    calls = []

    def post(payload, _):
        calls.append(payload)
        scores = [90, 68, 35] if len(calls) == 1 else [74]
        return {
            "status": "completed",
            "usage": {"input_tokens": 20, "output_tokens": 10},
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "scores": [
                                        {"number": i, "score": score}
                                        for i, score in enumerate(scores, 1)
                                    ]
                                }
                            ),
                        }
                    ],
                }
            ],
        }

    evaluator = adapter(tmp_path, post)
    rows = [
        ("a", "Official", "official"),
        ("b", "Border", "community"),
        ("c", "Below", "official"),
    ]
    scores = rank_batch(evaluator, rows, [("Example", "must")])
    assert scores == {"a": 90, "b": 71, "c": 35}
    assert "Example" in calls[0]["input"]
    assert "Border" in calls[1]["input"] and "Official" not in calls[1]["input"]
    assert [verdict(scores[key], source) for key, _, source in rows] == [
        "must",
        "useful",
        "skip",
    ]
    assert verdict(60, "official") == "useful"
    assert verdict(60, "community") == "skip"


@pytest.mark.parametrize("numbers", [[1, 1], [1, 3], [1]])
def test_rank_rejects_missing_duplicate_or_out_of_range_rows(tmp_path, numbers):
    def post(payload, key):
        return {
            "status": "completed",
            "usage": {"input_tokens": 20, "output_tokens": 10},
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "scores": [
                                        {"number": i, "score": 90} for i in numbers
                                    ]
                                }
                            ),
                        }
                    ],
                }
            ],
        }

    evaluator = adapter(tmp_path, post)
    assert (
        rank_batch(evaluator, [("a", "One", "official"), ("b", "Two", "research")], [])
        is None
    )
    assert evaluator.last_failure == "schema_error"
