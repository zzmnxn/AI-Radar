from datetime import date, datetime, timedelta, timezone

from pydantic import HttpUrl

from radar.demo import demo_research
from radar.models import BriefingV2, load_briefing
from radar.research import parse_batch
from radar.research_select import ResearchSettings
from radar.research_slice import run_research
from radar.slice import validate_snapshot

NOW = datetime(2026, 11, 29, 16, 7, tzinfo=timezone.utc)  # 11-30 01:07 KST


def run(data, now=NOW, **changes):
    load, evaluator, fetch = demo_research(now)
    options = dict(
        load=load,
        evaluator=evaluator,
        fetch=fetch,
        settings=ResearchSettings(),
        allow=lambda url: True,
    )
    return run_research(data, now, **options | changes)


def briefing(data, manifest):
    path = data / f"briefings/{manifest.published.date}.json"
    return load_briefing(path.read_bytes())


def test_publishes_a_v2_briefing_from_the_previous_batch(tmp_path):
    asked = []
    load, _, _ = demo_research(NOW)
    stats = {}
    manifest = run(
        tmp_path, load=lambda day: asked.append(day) or load(day), stats=stats
    )
    assert asked == [date(2026, 11, 29)]
    assert manifest.last_run.outcome == "ok"
    published = briefing(tmp_path, manifest)
    assert isinstance(published, BriefingV2) and len(published.cards) == 1
    assert published.coverage.runs_seen == 1
    assert len(published.coverage.missing) == 5
    counts = manifest.last_run.sources
    assert (counts.active, counts.complete, counts.failed) == (6, 1, 5)
    assert stats["selected"] == 1 and stats["findings"] == 1
    validate_snapshot(tmp_path, references=True)
    assert list((tmp_path / "state/research").glob("*.json"))


def test_empty_batch_keeps_the_previous_briefing(tmp_path):
    first = run(tmp_path)
    failed = run(
        tmp_path, NOW + timedelta(days=1), load=lambda day: parse_batch([], day)
    )
    assert (failed.last_run.outcome, failed.last_run.failed_stage) == (
        "failed",
        "research",
    )
    assert failed.published == first.published


def test_rerun_is_skipped_and_force_republishes_the_same_cards(tmp_path):
    first = run(tmp_path)
    assert run(tmp_path).last_run.outcome == "skipped"
    again = run(tmp_path, force=True)
    assert again.last_run.outcome == "ok"
    assert len(briefing(tmp_path, again).cards) == 1
    assert again.published.run_id != first.published.run_id


def test_next_day_passes_recent_cards_and_drops_unchanged_events(tmp_path):
    first = briefing(tmp_path, run(tmp_path))
    later = NOW + timedelta(days=1)
    _, evaluator, _ = demo_research(later)
    seen, judged = [], []

    def cluster(listing, recent):
        seen.extend(recent)
        return [
            Cluster(
                finding_numbers=[1],
                matches_event_id=recent[0]["event_id"],
                has_new_information=False,
            )
        ]

    from radar.research_events import Cluster

    evaluator.cluster = cluster
    evaluator.judge = lambda rows: judged.append(rows)
    stats = {}
    manifest = run(tmp_path, later, evaluator=evaluator, stats=stats)
    assert seen[0]["event_id"] == first.cards[0].event_id
    assert seen[0]["what"] and seen[0]["title"]
    assert judged == [] and stats["unchanged"] == 1
    second = briefing(tmp_path, manifest)
    assert second.cards == [] and second.headline_ko == "주목할 변화 적음"


def test_nothing_verified_still_publishes(tmp_path):
    manifest = run(tmp_path, fetch=lambda item, *, now: None)
    assert manifest.last_run.outcome == "ok"
    assert briefing(tmp_path, manifest).cards == []


def test_budget_block_without_cards_fails(tmp_path):
    _, evaluator, _ = demo_research(NOW)

    def blocked(payload):
        evaluator.last_budget_block = True

    evaluator.synthesize = blocked
    manifest = run(tmp_path, evaluator=evaluator)
    assert (manifest.last_run.outcome, manifest.last_run.failed_stage) == (
        "failed",
        "budget",
    )
    assert "deferred=1" in manifest.last_run.message


def test_model_failure_for_every_event_fails(tmp_path):
    _, evaluator, _ = demo_research(NOW)
    evaluator.judge = lambda rows: None
    manifest = run(tmp_path, evaluator=evaluator)
    assert manifest.last_run.failed_stage == "verify"
    assert manifest.published is None


def test_emerging_concepts_are_published(tmp_path):
    _, evaluator, _ = demo_research(NOW)
    load, _, _ = demo_research(NOW)

    def two_origins(day):
        batch = load(day)
        other = batch.findings[0].model_copy(deep=True)
        other.entry_key = "f:other"
        other.finding.original_url = HttpUrl("https://other.example.net/post")
        batch.findings.append(other)
        return batch

    evaluator.concepts = lambda rows: {
        event_id: ["agent skills"] for event_id, _ in rows
    }
    manifest = run(tmp_path, load=two_origins, evaluator=evaluator)
    assert [e.tag for e in briefing(tmp_path, manifest).emerging] == ["agent skills"]


def test_run_report_explanation_metrics(tmp_path):
    from radar.research import ResearchFinding

    load, evaluator, _ = demo_research(NOW)
    synthesize = evaluator.synthesize

    def batch_with_explanation(day):
        batch = load(day)
        row = batch.findings[0]
        row.finding = ResearchFinding.model_validate(
            row.finding.model_dump()
            | {
                "detailed_explanation": {
                    "what_is": "로컬 검색",
                    "how_it_works": "파일을 색인한다",
                    "difference": "서버가 필요 없다",
                    "limits": "확인 안 됨",
                },
                "sources": [{"summary_ko": "출처 요약"}, {"summary_ko": 123}],
            }
        )
        return batch

    def synthesize_with_explanation(payload):
        member = payload["members"][0]
        assert member["detailed_explanation"]["what_is"] == "로컬 검색"
        assert member["source_summaries"] == ["출처 요약"]
        response = synthesize(payload)
        return type(response).model_validate(
            response.model_dump()
            | {
                "explanation": {
                    "what_is": "로컬 검색",
                    "how_it_works": "파일을 색인한다",
                }
            }
        )

    evaluator.synthesize = synthesize_with_explanation
    stats = {}
    manifest = run(
        tmp_path, load=batch_with_explanation, evaluator=evaluator, stats=stats
    )

    assert stats["finding_explanation_coverage"] == 1.0
    assert stats["card_explanation_median_chars"] == 13
    assert briefing(tmp_path, manifest).cards[0].explanation.what_is == "로컬 검색"


def test_uncredible_events_publish_a_quiet_day_before_any_judging(tmp_path):
    stats = {}
    manifest = run(tmp_path, allow=lambda url: False, stats=stats)
    assert manifest.last_run.outcome == "ok"
    assert briefing(tmp_path, manifest).cards == []
    assert stats["rejected"] == {"not_credible": 1}


def test_unchecked_sources_fail_instead_of_looking_quiet(tmp_path):
    manifest = run(tmp_path, allow=lambda url: None)
    assert (manifest.last_run.outcome, manifest.last_run.failed_stage) == (
        "failed",
        "verify",
    )


def test_snapshot_written_on_quiet_day(tmp_path):
    import json
    from functools import partial

    from radar.discover.github import GitHubSettings, collect_github
    from radar.http import Response

    def github(url, **_):
        return Response(
            url,
            200,
            {},
            b'{"items":[{"full_name":"acme/tool","stargazers_count":60}],"total_count":1}',
        )

    discover = partial(
        collect_github,
        settings=GitHubSettings(queries=["topic:mcp"], max_findings=0),
        fetch=github,
        token=None,
    )
    manifest = run(tmp_path, load=lambda day: parse_batch([], day), discover=discover)
    assert manifest.last_run.outcome == "failed"
    path = tmp_path / "state/stars/2026-11-30.json"
    assert json.loads(path.read_bytes()) == {"acme/tool": 60}


def test_github_failure_does_not_block_run(tmp_path):
    from radar.http import FetchError

    def unavailable(*_):
        raise FetchError("timeout")

    stats = {}
    manifest = run(tmp_path, discover=unavailable, stats=stats)
    assert manifest.last_run.outcome == "ok"
    assert stats["github_discovery"]["errors"] == ["unavailable"]
    assert briefing(tmp_path, manifest).coverage.runs_expected == 6


def test_unexpected_github_error_does_not_block_run(tmp_path):
    def odd(*_):
        raise TypeError("odd payload")

    stats = {}
    manifest = run(tmp_path, discover=odd, stats=stats)
    assert manifest.last_run.outcome == "ok"
    assert stats["github_discovery"]["errors"] == ["unavailable"]


def test_discovery_excluded_from_coverage(tmp_path):
    from radar.discover.github import DiscoveryResult
    from radar.models import GitHubSignals

    stats = {}

    def discover(data, day, batch, published):
        # Reuse the demo's verifiable source to exercise the normal card path.
        [row, *_] = batch.findings
        finding = row.finding.model_copy(update={"signals": GitHubSignals(stars=70)})
        batch.findings.clear()
        return DiscoveryResult(findings=[finding])

    manifest = run(tmp_path, discover=discover, stats=stats)
    edition = briefing(tmp_path, manifest)
    assert edition.coverage.runs_expected == 6
    assert any(
        row.agent == "code_discover" and row.slot == "D"
        for card in edition.cards
        for row in card.found_by
    )
    assert any(card.signals and card.signals.stars == 70 for card in edition.cards)


def test_lane_filter_keeps_weekly_card_in_research_until_weekly_publication(tmp_path):
    import json
    from shutil import copyfile
    from types import SimpleNamespace

    from radar.editorial import sdk
    from radar.editorial.build import lane_filter_enabled, publish_editorial
    from radar.editorial.curate import run_live_shadow

    load, _, _ = demo_research(NOW)
    config = tmp_path / "config"
    config.mkdir()
    pipeline = config / "pipeline.yaml"
    copyfile("config/merge_overrides.yaml", config / "merge_overrides.yaml")

    def weekly_batch(day):
        batch = load(day)
        batch.findings[0].slot = "B"
        return batch

    for enabled in (False, True):
        pipeline.write_text(f"lanes: {{enabled: {str(enabled).lower()}}}\n")
        data = tmp_path / ("filtered" if enabled else "all")
        manifest = run(data, load=weekly_batch)
        [card] = briefing(data, manifest).cards
        assert card.lane == "weekly"
        day, run_id = manifest.published.date, manifest.published.run_id
        assert publish_editorial(data, day, run_id, preview=True, config=config) == "ok"
        path = data / f"editorial/feeds/{day}.json"
        feed = json.loads(path.read_bytes())
        assert (card.card_id in feed["tiers"]) is not enabled
        assert bool(feed["stories"]) is not enabled

        if enabled:
            # A filtered-out card must not reach the live chief.
            from unittest.mock import patch

            evaluator = SimpleNamespace(
                config=SimpleNamespace(model_for=lambda _: "fixture"),
                budget_state=lambda: SimpleNamespace(calls=0, estimated_usd=0),
            )
            with patch.object(
                sdk, "call_agent", side_effect=AssertionError("unexpected model call")
            ):
                report, _ = run_live_shadow(
                    data,
                    evaluator,
                    tmp_path / "shadow",
                    filter_lanes=lane_filter_enabled(config),
                )
            assert json.loads(report.read_bytes())["feed"]["tiers"] == {}


def test_prompt_drift_reported_for_mixed_versions(tmp_path):
    load, _, _ = demo_research(NOW)

    def mixed(day):
        batch = load(day)
        row = batch.findings[0]
        row.finding.prompt_version = "radar-research-v3.5-A"
        current = row.model_copy(deep=True)
        current.entry_key = "f:current-version"
        current.finding.prompt_version = "radar-research-v3.6-A"
        batch.findings.append(current)
        return batch

    manifest = run(tmp_path, load=mixed)
    [drift] = manifest.last_run.prompt_drift
    assert drift.model_dump() == {
        "agent": "claude_scheduled",
        "slot": "A",
        "seen": ["radar-research-v3.5-A", "radar-research-v3.6-A"],
        "expected": "radar-research-v3.6-A",
    }


def test_prompt_version_missing_reported_without_blocking_publication(tmp_path):
    manifest = run(tmp_path)
    assert manifest.last_run.outcome == "ok"
    assert briefing(tmp_path, manifest).cards
    [drift] = validate_snapshot(tmp_path).last_run.prompt_drift
    assert drift.seen == [None]


def test_prompt_drift_ignores_current_versions_and_code_discovery(tmp_path):
    load, _, _ = demo_research(NOW)

    def current(day):
        batch = load(day)
        row = batch.findings[0]
        row.finding.prompt_version = "radar-research-v3.6-A"
        discovered = row.model_copy(deep=True)
        discovered.entry_key = "f:discovered"
        discovered.agent = "code_discover"
        discovered.slot = "D"
        discovered.finding.prompt_version = None
        batch.findings.append(discovered)
        return batch

    assert run(tmp_path, load=current).last_run.prompt_drift == []


def test_prompt_drift_reads_canonical_header_and_survives_missing_file(
    tmp_path, monkeypatch
):
    from radar import research_slice

    prompts = tmp_path / "prompts"
    prompts.mkdir()
    monkeypatch.setattr(research_slice, "SLOT_PROMPTS", prompts)
    path = prompts / "slot-a.md"
    path.write_text("# Slot A\n\nPrompt version `local-v7-A`\n")

    manifest = run(tmp_path / "has-prompt")
    assert manifest.last_run.prompt_drift[0].expected == "local-v7-A"

    stats = {}
    path.unlink()
    manifest = run(tmp_path / "missing-prompt", stats=stats)
    assert manifest.last_run.outcome == "ok"
    assert manifest.last_run.prompt_drift == []
    assert "slot A: canonical prompt version unavailable" in stats["warnings"]


def _two_findings(load):
    """One finding that verifies and one, `f:late`, that the first judge fails."""

    def loader(day):
        batch = load(day)
        other = batch.findings[0].model_copy(deep=True)
        other.entry_key = "f:late"
        other.finding.original_url = HttpUrl("https://other.example.net/post")
        other.finding.claims[0].claim = "늦게 확인된 소식"
        batch.findings.append(other)
        return batch

    return loader


def test_an_event_the_judge_failed_on_is_tried_again_the_next_day(tmp_path):
    load, evaluator, _ = demo_research(NOW)
    evaluator.judge = lambda rows: (
        None if rows[0]["claim"] == "늦게 확인된 소식" else ["supported"] * len(rows)
    )
    first = run(tmp_path, load=_two_findings(load), evaluator=evaluator)
    assert len(briefing(tmp_path, first).cards) == 1

    later = NOW + timedelta(days=1)
    asked, stats = [], {}

    def next_load(day):
        asked.append(day)
        if day == date(2026, 11, 29):
            return _two_findings(load)(day)
        return load(day)

    second = run(tmp_path, later, load=next_load, stats=stats)
    assert asked == [date(2026, 11, 30), date(2026, 11, 29)]
    assert stats["retried"] == 1
    cards = briefing(tmp_path, second).cards
    assert [str(card.sources[0].url) for card in cards] == [
        "https://example.org/radar-demo"
    ]
    assert cards[0].claims[0].text == "늦게 확인된 소식"


def test_a_failed_reload_never_blocks_the_day(tmp_path):
    load, evaluator, _ = demo_research(NOW)
    evaluator.judge = lambda rows: (
        None if rows[0]["claim"] == "늦게 확인된 소식" else ["supported"] * len(rows)
    )
    run(tmp_path, load=_two_findings(load), evaluator=evaluator)

    def next_load(day):
        if day == date(2026, 11, 29):
            raise RuntimeError("database is away")
        return load(day)

    stats = {}
    manifest = run(tmp_path, NOW + timedelta(days=1), load=next_load, stats=stats)
    assert manifest.last_run.outcome == "ok"
    assert stats["retried"] == 0 and "retry batch unavailable" in stats["warnings"]
