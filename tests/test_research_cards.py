from pathlib import Path

from radar.models import CATEGORIES
from radar.llm import ModelConfig, OpenAIEvaluator, _structured_schema
from radar.research_cards import SynthCard, build_card

from test_research_verify import NOW, REDDIT, claim, event, run


def checked(*claims, **options):
    return run([event(*claims)], **options)[0]


def answer(**changes):
    return SynthCard.model_validate(
        {
            "title_ko": "예약 작업 30일",
            "category": "AI 코딩 도구",
            "tags": ["loop"],
            "tier": "worth_trying",
            "what": [{"text": "30일로 늘었다.", "claim_ids": ["f:1#0"]}],
            "why": [],
            "how": [],
            "detail": None,
            "constraints": [],
            "blocks": [],
            "detail_blocks": [],
            "interest_fit": 2,
            "actively_exploited": False,
        }
        | changes
    )


def build(result, response, allow_partial_why=True):
    return build_card(
        result, lambda payload: response, allow_partial_why=allow_partial_why
    )


def sentence(text, ref):
    return {"text": text, "claim_ids": [ref]}


MIXED = [
    claim(),
    claim(field="why", text="90일 자동화가 가능하다."),
    claim(field="how", quote=None),
]


def test_card_carries_only_cited_claims_and_provenance():
    card = build(checked(claim()), answer())
    assert [c.claim_id for c in card.claims] == ["f:1#0"]
    assert str(card.sources[0].url) == "https://example.org/post"
    assert card.found_by[0].agent == "claude_scheduled"
    assert (card.event_id, card.revision, card.verification) == ("e1", 1, "verified")


def test_sentences_citing_unverified_claims_are_dropped():
    response = answer(
        why=[sentence("부분 근거", "f:1#1"), sentence("없는 id", "nope")],
        how=[sentence("미검증", "f:1#2")],
    )
    card = build(checked(*MIXED), response)
    assert [s.text for s in card.why] == ["부분 근거"] and card.how == []
    assert build(checked(*MIXED), response, allow_partial_why=False).why == []


def test_card_without_what_is_discarded():
    response = answer(what=[sentence("근거 없음", "f:1#2")])
    assert build(checked(*MIXED), response) is None


def test_code_blocks_need_a_supported_how_claim():
    blocks = [
        {"type": "code", "lang": "sh", "code": "run"},
        {"type": "steps", "items": [{"title": "a", "body": "b", "code": "run"}]},
    ]
    card = build(checked(claim()), answer(blocks=blocks))
    assert [b.type for b in card.blocks] == ["steps"]
    assert card.blocks[0].items[0].code is None
    how = claim(field="how")
    card = build(
        checked(claim(), how),
        answer(blocks=blocks, how=[sentence("실행한다.", "f:1#1")]),
    )
    assert [b.type for b in card.blocks] == ["code", "steps"]


def test_community_event_is_watch_only():
    card = build(checked(claim(url=REDDIT)), answer(tier="must_know"))
    assert card.tier == "worth_watching" and card.verification == "community"
    assert card.claims[0].status == "community_unverified"


def test_failed_synthesis_gives_no_card():
    assert build(checked(claim()), None) is None


def test_schema_is_accepted_by_structured_outputs():
    text = str(_structured_schema(SynthCard.model_json_schema()))
    assert "oneOf" not in text and "discriminator" not in text and "anyOf" in text


def test_synthesis_retries_a_schema_error_once(tmp_path):
    calls = []

    def post(payload, key):
        calls.append(payload)
        text = "{}" if len(calls) == 1 else answer().model_dump_json()
        return {
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 10},
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": text}],
                }
            ],
        }

    config = ModelConfig(
        model="m",
        daily_budget_usd=1,
        input_usd_per_million=1,
        output_usd_per_million=1,
    )
    evaluator = OpenAIEvaluator(config, "k", tmp_path, NOW, post=post)
    assert evaluator.synthesize({"claims": []}) == answer()
    assert len(calls) == 2


def test_security_category_and_proposed_categories_reach_the_model():
    result = checked(claim())
    result.event.members[0].finding.proposed_categories = ["에이전트 확장 수단"]
    seen = []

    def synthesize(payload):
        seen.append(payload)
        return answer(category="보안·운영")

    card = build_card(result, synthesize, allow_partial_why=True)
    assert card.category == "보안·운영"
    assert seen[0]["members"][0]["proposed_categories"] == ["에이전트 확장 수단"]


def test_synthesis_prompt_defines_every_category():
    prompt = (Path(__file__).parent.parent / "prompts/synthesize.md").read_text(
        encoding="utf-8"
    )
    assert [name for name in CATEGORIES if f"- {name}:" not in prompt] == []


def test_detail_components_never_carry_commands():
    detail_blocks = [
        {"type": "facts", "items": [{"label": "버전", "value": "0.172.0"}]},
        {"type": "text", "title": "배경", "body": "설명"},
        {"type": "code", "lang": "sh", "code": "run"},
        {"type": "steps", "items": [{"title": "a", "body": "b", "code": "run"}]},
    ]
    how = claim(field="how")
    card = build(
        checked(claim(), how),
        answer(detail_blocks=detail_blocks, how=[sentence("실행한다.", "f:1#1")]),
    )
    # Memo content is unchecked, so no command is ever shown from it.
    assert [b.type for b in card.detail_blocks] == ["facts", "text", "steps"]
    assert card.detail_blocks[2].items[0].code is None


def test_synthesize_schema_has_optional_explanation():
    schema = SynthCard.model_json_schema()
    assert "explanation" not in schema["required"]
    strict = _structured_schema(schema)
    assert "explanation" in strict["required"]
    assert {"type": "null"} in strict["properties"]["explanation"]["anyOf"]


def test_card_without_explanation_still_valid():
    card = build(checked(claim()), answer())
    payload = card.model_dump(
        mode="json", exclude={"explanation", "changes", "digest_only"}
    )
    legacy = type(card).model_validate(payload)
    assert (
        legacy.explanation is None and legacy.changes == [] and not legacy.digest_only
    )


def test_lane_assignment_uses_slots_and_daily_overrides():
    cases = [
        (["A"], {}, "daily"),
        (["B"], {}, "weekly"),
        (["C", "D"], {}, "weekly"),
        (["B", "A"], {}, "daily"),
        (["D"], {"category": "보안·운영"}, "daily"),
        (["B"], {"change_kind": "deprecation"}, "daily"),
        (["C"], {"change_kind": "breaking"}, "daily"),
        (["D"], {"change_kind": "new_feature", "interest_fit": 3}, "daily"),
        (["C"], {"interest_fit": 3}, "weekly"),
    ]
    result = checked(claim())
    original = result.event.members[0]
    for slots, changes, expected in cases:
        result.event.members = [
            original.model_copy(update={"slot": slot}) for slot in slots
        ]
        card = build(result, answer(**changes))
        assert card.lane == expected, (slots, changes)


def test_release_changes_listed():
    result = checked(claim(), claim())
    response = answer(
        changes=[
            dict(sentence("기능 추가", "f:1#0"), kind="new_feature"),
            dict(sentence("보안 수정", "f:1#1"), kind="security"),
            dict(sentence("미검증 변경", "missing"), kind="breaking"),
        ]
    )
    card = build(result, response)
    assert [change.kind for change in card.changes] == ["security", "new_feature"]
    assert card.title_ko == "보안 수정"
    assert card.lane == "daily" and not card.digest_only
    assert {claim.claim_id for claim in card.claims} == {"f:1#0", "f:1#1"}


def test_fix_only_release_goes_weekly():
    response = answer(changes=[dict(sentence("오류 수정", "f:1#0"), kind="fix")])
    card = build(checked(claim()), response)
    assert card.lane == "weekly" and card.digest_only


def test_fix_only_security_or_deprecation_stays_daily():
    fix = [dict(sentence("취약점 수정", "f:1#0"), kind="fix")]
    for extra in ({"category": "보안·운영"}, {"change_kind": "deprecation"}):
        card = build(checked(claim()), answer(changes=fix, **extra))
        assert card.lane == "daily" and not card.digest_only, extra


def test_security_fits_the_reader_only_through_a_named_tool():
    security = dict(category="보안·운영", interest_fit=3)
    assert build(checked(claim()), answer(**security)).interest_fit == 2
    named = answer(**security, affected_tool="Codex")
    codex = checked(claim(text="Codex 저장소가 공격받았다."))
    assert build(codex, named).interest_fit == 3
    # The evidence has to name the tool too; an advisory URL on GitHub does not.
    assert build(checked(claim()), named).interest_fit == 2
    # Only security cards depend on the tool.
    assert build(checked(claim()), answer(interest_fit=3)).interest_fit == 3


def test_the_most_important_finding_is_read_first():
    result = checked(claim())
    minor = result.event.members[0]
    major = minor.model_copy(deep=True, update={"entry_key": "f:2"})
    major.finding.importance.level = 5
    result = run([result.event.model_copy(update={"members": [minor, major]})])[0]
    major.finding.title = "새 모델 출시"
    seen = []

    def synthesize(payload):
        seen.append(payload)
        return answer()

    build_card(result, synthesize, allow_partial_why=True)
    assert seen[0]["members"][0]["title"] == "새 모델 출시"
    assert [row["id"] for row in seen[0]["claims"]] == ["f:2#0", "f:1#0"]
