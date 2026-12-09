import json

import pytest
from pydantic import ValidationError

from radar.models import Briefing, BriefingV2, ResearchCard, load_briefing
from radar.select import shown_rows

BLOCKS = [
    {
        "type": "steps",
        "items": [{"title": "설치", "body": "설치한다", "code": "a <b>"}],
    },
    {"type": "code", "lang": "toml", "code": "[a]\nb = 1"},
    {"type": "comparison", "columns": ["이전", "이후"], "rows": [["7일", "30일"]]},
    {"type": "checklist", "items": ["버전 확인"]},
    {"type": "callout", "tone": "warn", "text": "베타 기능"},
    {"type": "advisory", "ids": ["CVE-2026-0001"], "affected": "1.x", "action": "갱신"},
    {"type": "timeline", "items": [{"date": "2026-11-30", "label": "기본값 변경"}]},
]


def card(**changes):
    return {
        "card_id": "card_a",
        "event_id": "event_a",
        "revision": 1,
        "title_ko": "제목",
        "category": "에이전트 확장",
        "tags": [],
        "tier": "must_know",
        "what": [{"text": "추가됐다.", "claim_ids": ["c1"]}],
        "why": [],
        "how": [],
        "sources": [{"url": "https://example.org/a", "title": "원문"}],
        "found_by": [{"agent": "claude_scheduled", "slot": "A"}],
        "claims": [
            {
                "claim_id": "c1",
                "text": "추가됐다.",
                "url": "https://example.org/a",
                "quote": "Added",
                "status": "supported",
            }
        ],
        "verification": "verified",
        "score": 80,
        "blocks": BLOCKS[:4],
    } | changes


def briefing(**changes):
    return {
        "schema_version": 2,
        "date": "2026-11-27",
        "run_id": "run",
        "generated_at": "2026-11-27T01:07:00+09:00",
        "headline_ko": "제목",
        "cards": [card(card_id=f"card_{i}", event_id=f"e{i}") for i in range(7)],
        "emerging": [],
        "coverage": {
            "runs_expected": 6,
            "runs_seen": 5,
            "missing": [{"agent": "claude_scheduled", "slot": "C"}],
            "incomplete": [],
            "rejected_rows": 0,
        },
    } | changes


def test_round_trip_without_card_cap():
    original = BriefingV2.model_validate(briefing())
    loaded = load_briefing(original.model_dump_json())
    assert loaded == original and len(loaded.cards) == 7
    assert shown_rows(loaded)[0]["event_id"] == "e0"


@pytest.mark.parametrize("block", BLOCKS)
def test_blocks_are_accepted(block):
    assert ResearchCard.model_validate(card(blocks=[block])).blocks[0].type


@pytest.mark.parametrize(
    "changes",
    [
        {"blocks": [{"type": "html", "text": "x"}]},
        {"blocks": [{"type": "callout", "tone": "info", "text": "<img src=x>"}]},
        {"blocks": [{"type": "checklist", "items": ["[링크](https://e.org)"]}]},
        {"blocks": [{"type": "comparison", "columns": ["a", "b"], "rows": [["1"]]}]},
        {"blocks": BLOCKS},
        {"sources": [{"url": "javascript:alert(1)", "title": "x"}]},
        {"what": [{"text": "근거 없음", "claim_ids": []}]},
        {"what": [{"text": "없는 참조", "claim_ids": ["c9"]}]},
    ],
)
def test_invalid_cards_are_rejected(changes):
    with pytest.raises(ValidationError):
        ResearchCard.model_validate(card(**changes))


def test_v1_still_loads():
    v1 = {
        "date": "2026-11-22",
        "run_id": "r",
        "generated_at": "2026-11-22T01:00:00+09:00",
        "counts": dict.fromkeys(
            [
                "raw",
                "events",
                "candidates",
                "analyzed",
                "accepted",
                "selected",
                "deferred",
            ],
            0,
        ),
        "headline_ko": "없음",
        "cards": [],
        "emerging": [],
    }
    assert isinstance(load_briefing(json.dumps(v1)), Briefing)


def test_old_card_defaults_daily():
    assert ResearchCard.model_validate(card()).lane == "daily"
