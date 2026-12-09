from datetime import date

import pytest
from pydantic import HttpUrl

from radar.research import parse_batch
from radar.research_events import Cluster, group_events

from test_research import rows


def findings():
    return parse_batch(rows(), date(2026, 11, 27)).findings


def number(items, prefix):
    return next(i for i, f in enumerate(items, 1) if f.entry_key.startswith(prefix))


def keys(event):
    return sorted(m.entry_key for m in event.members)


def test_llm_groups_across_agents_and_urls():
    items = findings()
    skills = [number(items, "f:70c66d1c"), number(items, "f:d22e496a")]
    seen = []

    def cluster(listing, recent):
        seen.extend(listing)
        return [
            Cluster(
                finding_numbers=skills, matches_event_id=None, has_new_information=False
            )
        ]

    events, fallback = group_events(items, cluster)
    assert not fallback
    merged = next(e for e in events if len(e.members) == 3)
    assert keys(merged) == ["f:70c66d1c", "f:b4d25e9a", "f:d22e496a"]
    assert merged.agents == ["chatgpt_scheduled", "claude_scheduled"]
    assert merged.revision == 1
    # Findings the model left out stay as their own events.
    assert sum(len(e.members) for e in events) == len(items)
    assert len({e.event_id for e in events}) == len(events)
    assert seen[0]["number"] == 1 and seen[0]["url"]


def test_match_with_recent_event_raises_revision():
    items = findings()
    recent = [{"event_id": "event_old", "revision": 2, "title": "이전"}]
    answer = [
        Cluster(
            finding_numbers=[1], matches_event_id="event_old", has_new_information=True
        ),
        Cluster(
            finding_numbers=[2], matches_event_id="event_old", has_new_information=True
        ),
        Cluster(
            finding_numbers=[3],
            matches_event_id="event_unknown",
            has_new_information=True,
        ),
    ]
    events, _ = group_events(items, lambda *a: answer, recent=recent)
    old = [e for e in events if e.event_id == "event_old"]
    assert len(old) == 1 and old[0].revision == 3
    assert all(e.revision == 1 for e in events if e.event_id != "event_old")


def test_unknown_and_repeated_numbers_are_ignored():
    items = findings()
    answer = [
        Cluster(
            finding_numbers=[1, 99, 0], matches_event_id=None, has_new_information=False
        ),
        Cluster(
            finding_numbers=[1, 2], matches_event_id=None, has_new_information=False
        ),
    ]
    events, _ = group_events(items, lambda *a: answer)
    assert sum(len(e.members) for e in events) == len(items)


def test_fallback_merges_only_specific_urls():
    items = findings()
    events, fallback = group_events(items, lambda *a: None)
    assert fallback
    grouped = sorted(keys(e) for e in events if len(e.members) > 1)
    # Same release tag merges; the shared CHANGELOG.md URL does not.
    assert grouped == [["f:70c66d1c", "f:b4d25e9a"]]


def test_event_id_is_stable():
    first, _ = group_events(findings(), lambda *a: None)
    second, _ = group_events(findings(), lambda *a: None)
    assert [e.event_id for e in first] == [e.event_id for e in second]


def test_match_without_new_information_keeps_the_revision():
    recent = [{"event_id": "event_old", "revision": 2, "title": "이전"}]
    answer = [
        Cluster(
            finding_numbers=[1],
            matches_event_id="event_old",
            has_new_information=False,
        )
    ]
    events, _ = group_events(findings(), lambda *a: answer, recent=recent)
    assert next(e for e in events if e.event_id == "event_old").revision == 2


def test_identity_premerge_same_release():
    items = findings()[:2]
    seen = []

    def cluster(listing, recent):
        seen.extend(listing)
        return []

    events, _ = group_events(items, cluster)
    assert len(seen) == 1
    assert len(events) == 1 and events[0].members == items


@pytest.mark.parametrize(
    "other",
    [
        "https://github.com/openai/codex/releases/tag/v2.1.333",
        "https://github.com/anthropics/claude-code/releases/tag/v2.1.333",
        "https://github.com/openai/codex/blob/main/CHANGELOG.md",
    ],
)
def test_cluster_cannot_merge_different_products(other):
    items = findings()[:3]
    items[2].finding.original_url = HttpUrl(other)
    result = Cluster(
        finding_numbers=[1, 3], matches_event_id=None, has_new_information=False
    )
    events, _ = group_events(items, lambda *_: [result])
    assert [event.members for event in events] == [items[:2], items[2:]]


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/anthropics/claude-code",
        "https://example.com/post",
    ],
)
def test_identity_premerge_normalized_urls(url):
    items = findings()[:2]
    items[0].finding.original_url = HttpUrl(url)
    items[1].finding.original_url = HttpUrl(url + "?utm_source=test#details")
    events, fallback = group_events(items, lambda *_: None)
    assert fallback and len(events) == 1 and events[0].members == items


@pytest.mark.parametrize(
    "urls",
    [
        [
            "https://openai.com/index/codex-update",
            "https://help.openai.com/en/articles/codex-notes",
        ],
        [
            "https://github.com/openai/codex/releases/tag/v1.2.0",
            "https://openai.com/index/codex-1-2",
        ],
    ],
)
def test_cluster_still_merges_different_urls_of_one_change(urls):
    items = findings()[:2]
    for item, url in zip(items, urls):
        item.finding.original_url = HttpUrl(url)
    result = Cluster(
        finding_numbers=[1, 2], matches_event_id=None, has_new_information=False
    )
    events, _ = group_events(items, lambda *_: [result])
    assert [event.members for event in events] == [items]
