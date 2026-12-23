import hashlib
import json
from shutil import copytree

import pytest
from test_editorial_fixtures import FIXTURE

from radar.editorial.curate import run_recorded_shadow


def _chief_answer(output_type, recorded):
    return output_type.model_validate(
        {
            "tiers": [],
            "ranked": [
                {"card_id": key, "reason": "직접 써볼 만한 도구"}
                for key in recorded["ranked_card_ids"]
            ],
            "action_needed": [],
        }
    )


@pytest.fixture
def shadow(tmp_path):
    data = tmp_path / "data"
    copytree(FIXTURE, data)
    manifest = json.loads((data / "research-manifest.json").read_bytes())
    manifest["published"]["files"] = {
        name: digest
        for name, digest in manifest["published"]["files"].items()
        if (data / name).exists()
    }
    (data / "manifest.json").write_text(json.dumps(manifest))
    return data, data / "recorded/2026-12-01.json", tmp_path / "out"


def test_recorded_run_and_replay_keep_public_bytes(shadow):
    data, recorded, destination = shadow

    def hashes():
        return {
            p: hashlib.sha256(p.read_bytes()).hexdigest() for p in data.rglob("*.json")
        }

    before = hashes()
    path, replay = run_recorded_shadow(data, recorded, destination)
    report = json.loads(path.read_bytes())
    assert not replay and report["model_calls"] == 0
    assert [story["content"]["type"] for story in report["feed"]["stories"]] == [
        "story",
        "chat",
    ]
    assert run_recorded_shadow(data, recorded, destination) == (path, True)
    assert hashes() == before


def test_zero_story_day(shadow):
    data, recorded, destination = shadow
    recorded.write_text('{"curator":{"ranked_card_ids":[]},"editor":{}}')
    path, _ = run_recorded_shadow(data, recorded, destination)
    assert json.loads(path.read_bytes())["feed"]["stories"] == []


@pytest.mark.parametrize("refill_succeeds", [True, False])
def test_invalid_claim_drops_and_refills_once(shadow, refill_succeeds):
    data, recorded, destination = shadow
    raw = json.loads(recorded.read_bytes())
    first = raw["curator"]["ranked_card_ids"][0]
    template = raw["editor"][first]
    briefing = json.loads((data / "briefings/2026-12-01.json").read_bytes())
    candidates = [
        card
        for card in briefing["cards"]
        if card["card_id"] not in raw["editor"]
        and all(claim["status"] == "supported" for claim in card["claims"])
    ][:5]
    raw["curator"]["ranked_card_ids"] += [card["card_id"] for card in candidates[:5]]
    raw["editor"][first]["content"] = {
        "type": "story",
        "paragraphs": [{"text": "근거 누락", "claim_ids": ["unknown"]}],
    }
    # Generate a complete snapshot so the extra cards can be addressed by the Editor.
    from datetime import date
    from pathlib import Path

    from radar.editorial.build import publish_editorial
    from radar.models import Manifest

    research = Manifest.model_validate_json(
        (data / "manifest.json").read_bytes()
    ).published
    editorial_path = data / "editorial/manifest.json"
    manifest = json.loads(editorial_path.read_bytes())
    manifest["source_history_sha256"] = "0" * 64
    editorial_path.write_text(json.dumps(manifest))
    assert (
        publish_editorial(
            data,
            date(2026, 12, 1),
            research.run_id,
            preview=True,
            config=Path("config"),
        )
        == "ok"
    )
    technologies = {}
    for path in (data / "editorial/tech").glob("*.json"):
        detail = json.loads(path.read_bytes())
        technologies.update(
            (article["card_id"], detail["technology_id"])
            for article in detail["articles"]
        )

    for key, story in raw["editor"].items():
        story["technology_id"] = technologies[key]

    for index, card in enumerate(candidates):
        if index == 3 and not refill_succeeds:
            continue
        key = card["card_id"]
        raw["editor"][key] = {
            **template,
            "story_id": key,
            "technology_id": technologies[key],
            "primary_card_id": key,
            "source_card_ids": [key],
            "what": card["what"][0],
            "why": None,
            "related_card_ids": [],
            "content": {"type": "story", "paragraphs": [card["what"][0]]},
        }
    recorded.write_text(json.dumps(raw))
    path, _ = run_recorded_shadow(data, recorded, destination)
    result = json.loads(path.read_bytes())
    assert result["dropped"][0]["code"] == "unknown_claim_id"
    assert len(result["feed"]["stories"]) == (5 if refill_succeeds else 4)
    assert all(
        story["primary_card_id"] != candidates[4]["card_id"]
        for story in result["feed"]["stories"]
    ), result["dropped"]


def test_shadow_failure_leaves_public_files_and_no_output(shadow, monkeypatch):
    from radar.publish import StageFailure

    data, recorded, destination = shadow
    manifest = data / "editorial/manifest.json"
    feed = data / "editorial/feeds/2026-12-01.json"
    before = manifest.read_bytes(), feed.read_bytes()
    monkeypatch.setenv("RADAR_FAIL_STAGE", "editorial")
    with pytest.raises(StageFailure):
        run_recorded_shadow(data, recorded, destination)
    assert (manifest.read_bytes(), feed.read_bytes()) == before
    assert not destination.exists()


@pytest.mark.parametrize("retry_timeout", [False, True])
def test_live_shadow_reuses_validated_feed_without_calls(
    shadow, monkeypatch, retry_timeout
):
    from decimal import Decimal
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.curate import run_live_shadow

    data, recorded, destination = shadow
    answers = json.loads(recorded.read_bytes())
    before = (data / "editorial/manifest.json").read_bytes()
    calls = []
    evaluator = SimpleNamespace(
        config=SimpleNamespace(model_for=lambda _: "test-model"),
        budget_state=lambda: SimpleNamespace(
            calls=len(calls), estimated_usd=Decimal("0.01") * len(calls)
        ),
    )

    def fake_call(evaluator, role, instructions, payload, output_type):
        calls.append(role)
        if role == "curator":
            ids = {row["card_id"] for row in payload["candidates"]}
            assert ids.issuperset(answers["curator"]["ranked_card_ids"])
            return _chief_answer(output_type, answers["curator"])
        if retry_timeout and len(calls) == 2:
            evaluator.last_failure = "timeout"
            return None
        [candidate] = payload["candidates"]
        return output_type.model_validate(
            {"stories": [answers["editor"][candidate["primary_card_id"]]]}
        )

    monkeypatch.setattr(sdk, "call_agent", fake_call)
    path, reused = run_live_shadow(data, evaluator, destination)
    report = json.loads(path.read_bytes())
    assert reused is False
    assert report["mode"] == "live"
    assert report["model_calls"] == len(calls) == 3
    if retry_timeout:
        assert report["retryable"]
        assert report["dropped"][0]["code"] == "timeout"
        assert len(report["feed"]["stories"]) == 1
        assert run_live_shadow(data, evaluator, destination) == (path, False)
        report = json.loads(path.read_bytes())
        assert report["model_calls"] == 4
        assert report["estimated_usd"] == "0.04"
        assert not report["retryable"]
    assert len(report["feed"]["stories"]) == 2
    assert all(story["why_source"] == "chief" for story in report["feed"]["stories"])
    assert all(story["why_reason"] for story in report["feed"]["stories"])
    assert run_live_shadow(data, evaluator, destination) == (path, True)
    assert calls == ["curator", "editor", "editor"] + (
        ["editor"] if retry_timeout else []
    )
    assert (data / "editorial/manifest.json").read_bytes() == before

    # The standalone report may have changed since the shadow run. Promotion
    # validates checkpointed answers again while holding the publication lock.
    from radar.editorial.curate import publish_agent_feed

    report["feed"]["stories"] = []
    path.write_text(json.dumps(report))
    assert publish_agent_feed(data, destination, None, lambda: evaluator) == "ok"
    assert len(calls) == (4 if retry_timeout else 3)
    promoted = json.loads((data / "editorial/feeds/2026-12-01.json").read_bytes())
    assert promoted["editorial_run_id"].startswith("agent-")
    assert len(promoted["stories"]) == 2
    published = (data / "editorial/manifest.json").read_bytes()
    assert (
        publish_agent_feed(
            data,
            destination,
            None,
            lambda: pytest.fail("unexpected evaluator initialization"),
        )
        == "skipped"
    )
    assert (data / "editorial/manifest.json").read_bytes() == published


def test_live_cli_reports_missing_sdk_before_settings_or_budget(
    shadow, monkeypatch, capsys
):
    import sys

    from radar.__main__ import main
    from radar.editorial import sdk

    data, _, _ = shadow
    monkeypatch.setattr(sdk, "sdk_available", lambda: False)
    monkeypatch.setattr(
        sys, "argv", ["radar", "run", "--editorial-shadow", "--data", str(data)]
    )
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 1
    assert "uv sync --extra editorial" in capsys.readouterr().err
    assert not (data / "state/llm-budget.json").exists()


def test_agent_publication_timeout_keeps_baseline_and_research(shadow, monkeypatch):
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.curate import publish_agent_feed

    data, recorded, destination = shadow
    selection = json.loads(recorded.read_bytes())["curator"]
    evaluator = SimpleNamespace(
        config=SimpleNamespace(model_for=lambda _: "test-model"),
        budget_state=lambda: SimpleNamespace(calls=0, estimated_usd=0),
        last_failure="timeout",
    )

    def timeout(evaluator, role, instructions, payload, output_type):
        return _chief_answer(output_type, selection) if role == "curator" else None

    monkeypatch.setattr(sdk, "call_agent", timeout)
    paths = [data / "manifest.json", *sorted((data / "editorial").rglob("*.json"))]
    before = [path.read_bytes() for path in paths]
    assert (
        publish_agent_feed(data, destination, None, lambda: evaluator)
        == "baseline_retained"
    )
    assert [path.read_bytes() for path in paths] == before


def test_chief_tiers_cover_candidates_and_apply_caps(shadow):
    from radar.editorial.curate import ChiefDaily, _chief_result
    from radar.models import load_briefing

    data, _, _ = shadow
    first, second, third, *_ = load_briefing(
        (data / "briefings/2026-12-01.json").read_bytes()
    ).cards
    first = first.model_copy(update={"verification": "partial"})
    second = second.model_copy(
        update={
            "category": "보안·운영",
            "verification": "verified",
            "interest_fit": 0,
            "actively_exploited": False,
        }
    )
    selection = ChiefDaily.model_validate(
        {
            "tiers": [
                {"card_id": key, "tier": "must_know"}
                for key in (first.card_id, second.card_id, "unknown")
            ],
            "ranked": [
                {"card_id": "unknown", "reason": "Ignored"},
                {"card_id": first.card_id, "reason": "Selected"},
            ],
            "action_needed": [],
        }
    )
    tiers, picks, actions, overrides = _chief_result(selection, [first, second, third])
    assert tiers == {
        first.card_id: "worth_trying",
        second.card_id: "worth_watching",
        third.card_id: third.tier,
    }
    assert picks == {first.card_id: "Selected"}
    assert actions == []
    assert {row["card_id"] for row in overrides} == {first.card_id, second.card_id}


def test_chief_failure_publishes_fallback(shadow, monkeypatch):
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.build import check_editorial
    from radar.editorial.curate import publish_agent_feed
    from radar.slice import validate_snapshot

    data, _, destination = shadow
    evaluator = SimpleNamespace(
        config=SimpleNamespace(model_for=lambda _: "test-model"),
        budget_state=lambda: SimpleNamespace(calls=0, estimated_usd=0),
        last_failure="budget",
    )
    monkeypatch.setattr(sdk, "call_agent", lambda *_: None)
    research_path = data / "manifest.json"
    feed_path = data / "editorial/feeds/2026-12-01.json"
    research_before = research_path.read_bytes()
    stories = json.loads(feed_path.read_bytes())["stories"]
    assert (
        publish_agent_feed(data, destination, None, lambda: evaluator)
        == "baseline_retained"
    )
    feed = json.loads(feed_path.read_bytes())
    assert feed["fallback"] and feed["fallback_reason"] == "budget"
    assert [story["story_id"] for story in feed["stories"]] == [
        s["story_id"] for s in stories
    ]
    assert research_path.read_bytes() == research_before
    check_editorial(data, validate_snapshot(data).published)


def test_archive_uses_chief_tiers(shadow, monkeypatch):
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.curate import publish_agent_feed

    data, _, destination = shadow
    feed_path = data / "editorial/feeds/2026-12-01.json"
    archive_path = data / "editorial/archive.json"
    evaluator = SimpleNamespace(
        config=SimpleNamespace(model_for=lambda _: "test-model"),
        budget_state=lambda: SimpleNamespace(calls=1, estimated_usd=0),
    )

    def call(evaluator, role, instructions, payload, output_type):
        assert role == "curator"
        return output_type.model_validate(
            {
                "tiers": [
                    {"card_id": card["card_id"], "tier": "worth_trying"}
                    for card in payload["candidates"]
                ],
                "ranked": [],
                "action_needed": [],
            }
        )

    monkeypatch.setattr(sdk, "call_agent", call)
    assert publish_agent_feed(data, destination, None, lambda: evaluator) == "ok"
    feed = json.loads(feed_path.read_bytes())
    assert not feed["fallback"]
    assert set(feed["tiers"].values()) == {"worth_trying"}
    items = json.loads(archive_path.read_bytes())["items"]
    updated = [
        item for item in items if item["representative_card_id"] in feed["tiers"]
    ]
    assert updated and all(item["tier"] == "worth_trying" for item in updated)
    ledger = json.loads((data / "editorial/exposure.json").read_bytes())["items"]
    today = [
        entry
        for entries in ledger.values()
        for entry in entries
        if entry["edition"] == feed["date"] and entry["section"] == "today"
    ]
    assert len(today) == len(feed["stories"])


def test_chief_security_recheck_uses_given_settings(shadow, monkeypatch):
    from radar.editorial import curate
    from radar.editorial.curate import ChiefDaily, _chief_result
    from radar.models import load_briefing
    from radar.research_select import ResearchSettings

    data, _, _ = shadow
    card = load_briefing((data / "briefings/2026-12-01.json").read_bytes()).cards[0]
    card = card.model_copy(update={"category": "보안·운영", "verification": "verified"})
    seen = []

    def spy(card, score, settings):
        seen.append(settings)
        return "worth_watching"

    monkeypatch.setattr(curate, "_tier", spy)
    selection = ChiefDaily.model_validate(
        {
            "tiers": [{"card_id": card.card_id, "tier": "must_know"}],
            "ranked": [],
            "action_needed": [],
        }
    )
    custom = ResearchSettings(must_know_score=42)
    _chief_result(selection, [card], settings=custom)
    _chief_result(selection, [card])
    assert seen[0] is custom
    assert seen[1].must_know_score == 75  # loaded from config/pipeline.yaml


def test_chief_input_too_large_publishes_distinct_reason(shadow, monkeypatch):
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.curate import publish_agent_feed

    data, _, destination = shadow
    evaluator = SimpleNamespace(
        config=SimpleNamespace(model_for=lambda _: "test-model"),
        budget_state=lambda: SimpleNamespace(calls=0, estimated_usd=0),
        last_failure=None,
        last_error=None,
    )

    def too_large(evaluator, *_, **__):
        evaluator.last_failure = "input_too_large"

    monkeypatch.setattr(sdk, "call_agent", too_large)
    assert (
        publish_agent_feed(data, destination, None, lambda: evaluator)
        == "baseline_retained"
    )
    feed = json.loads((data / "editorial/feeds/2026-12-01.json").read_bytes())
    assert feed["fallback"] and feed["fallback_reason"] == "input_too_large"


def test_call_agent_flags_oversized_input(monkeypatch):
    from types import SimpleNamespace

    from radar.editorial import sdk

    monkeypatch.setattr(sdk, "require_sdk", lambda: None)
    monkeypatch.setattr(
        sdk, "_input_tokens", lambda *_: sdk.EDITORIAL_MAX_INPUT_TOKENS + 1
    )
    evaluator = SimpleNamespace(last_failure=None, last_error=None)
    assert sdk.call_agent(evaluator, "chief", "x", {}, dict) is None
    assert evaluator.last_failure == "input_too_large"


def _fixture_cards(shadow):
    from radar.models import load_briefing

    return load_briefing((shadow[0] / "briefings/2026-12-01.json").read_bytes())


def test_today_leaves_out_security_news_about_other_products(shadow):
    from radar.editorial.build import _today_cards

    briefing = _fixture_cards(shadow)
    cards = [
        briefing.cards[index].model_copy(
            update={"category": "보안·운영", "interest_fit": fit, "lane": "daily"}
            | {"actively_exploited": True}
        )
        for index, fit in enumerate((3, 2, None))
    ]
    other = briefing.cards[3].model_copy(update={"interest_fit": 0, "lane": "daily"})
    briefing = briefing.model_copy(update={"cards": [*cards, other]})
    kept = [card.card_id for card in _today_cards(briefing, True)]
    assert kept == [cards[0].card_id, other.card_id]


def test_curator_sees_stars_only_when_the_repository_is_the_news(shadow):
    from radar.editorial.curate import _candidates
    from radar.models import GitHubSignals, ResearchSource

    card = _fixture_cards(shadow).cards[0]

    def row(url):
        source = ResearchSource(url=url, title="t")
        signals = GitHubSignals(stars=84755, delta_7d=225, delta_days=5)
        update = {"sources": [source], "signals": signals}
        return _candidates([card.model_copy(update=update)], None)[0]

    assert row("https://github.com/o/tool")["stars"] == 84755
    advisory = row("https://github.com/vitejs/vite/security/advisories/GHSA-1")
    release = row("https://github.com/openai/codex/releases/tag/v1")
    assert not {"stars", "delta_7d"} & (advisory.keys() | release.keys())
