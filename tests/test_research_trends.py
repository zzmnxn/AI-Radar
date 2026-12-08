from datetime import date, timedelta

from radar.research import parse_batch
from radar.research_events import group_events
from radar.research_trends import record_research_trends

from test_research import rows

DAY = date(2026, 11, 28)


def events():
    findings = parse_batch(rows(), date(2026, 11, 27)).findings
    return group_events(findings, lambda *a: None)[0]


def other_host(items):
    """The fixture has two GitHub owners; tag one event of each."""
    by_url = {str(e.members[0].finding.original_url): e for e in items}
    return [
        next(e for url, e in by_url.items() if "openai/codex" in url),
        next(e for url, e in by_url.items() if "anthropics/" in url),
    ]


def test_concept_shared_by_two_organisations_is_a_discovery(tmp_path):
    items = events()
    tagged = other_host(items)
    asked = []

    def concepts(titles):
        asked.extend(titles)
        return {e.event_id: ["agent skills"] for e in tagged}

    (found,) = record_research_trends(tmp_path, DAY, items, 6, concepts)
    assert (found.tag, found.kind) == ("agent skills", "discovery")
    assert {s.event_id for s in found.sources} == {e.event_id for e in tagged}
    assert {s.org for s in found.sources} == {"openai", "anthropics"}
    assert len(asked) == len(items)
    assert (tmp_path / "2026-11-28.json").is_file()


def test_history_carries_over_days_and_failure_adds_nothing(tmp_path):
    items = events()
    first, second = other_host(items)
    record_research_trends(
        tmp_path, DAY, [first], 6, lambda t: {first.event_id: ["agent skills"]}
    )
    (found,) = record_research_trends(
        tmp_path,
        DAY + timedelta(days=1),
        [second],
        6,
        lambda t: {second.event_id: ["agent skills"]},
    )
    assert len(found.sources) == 2

    def broken(titles):
        raise RuntimeError

    later = DAY + timedelta(days=30)
    assert record_research_trends(tmp_path, later, items, 6, broken) == []


def test_evidence_links_pass_the_same_credibility_gate(tmp_path):
    items = events()
    tagged = other_host(items)

    def concepts(titles):
        return {e.event_id: ["agent skills"] for e in tagged}

    def only_openai(url):
        return "openai/" in str(url)

    (found,) = record_research_trends(tmp_path, DAY, items, 6, concepts, only_openai)
    assert [s.org for s in found.sources] == ["openai"]
    nothing = record_research_trends(
        tmp_path, DAY, items, 6, concepts, lambda url: False
    )
    assert nothing == []
