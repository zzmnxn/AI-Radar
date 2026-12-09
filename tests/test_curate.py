import hashlib
import json
from shutil import copytree

import pytest
from test_editorial_fixtures import FIXTURE

from radar.editorial.curate import run_recorded_shadow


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
            return output_type.model_validate(answers["curator"])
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
        return output_type.model_validate(selection) if role == "curator" else None

    monkeypatch.setattr(sdk, "call_agent", timeout)
    paths = [data / "manifest.json", *sorted((data / "editorial").rglob("*.json"))]
    before = [path.read_bytes() for path in paths]
    assert (
        publish_agent_feed(data, destination, None, lambda: evaluator)
        == "baseline_retained"
    )
    assert [path.read_bytes() for path in paths] == before
