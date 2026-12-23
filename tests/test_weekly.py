import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from radar.discord import build_weekly_payload
from radar.editorial import exposure, weekly
from radar.models import GitHubSignals, ReleaseChange, ResearchCard, load_briefing

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 9)  # Wednesday; covers 2026-11-30..2026-12-06


def base_card():
    briefing = load_briefing((ROOT / "data/briefings/2026-12-09.json").read_bytes())
    return next(card for card in briefing.cards if isinstance(card, ResearchCard))


def card(key, *, repo=None, suspect=False, digest=False, revision=1):
    template = base_card()
    source = template.sources[0].model_copy(
        update={
            "url": f"https://github.com/{repo}" if repo else template.sources[0].url
        }
    )
    return template.model_copy(
        update={
            "card_id": f"card_{key}",
            "event_id": f"event_{key}",
            "revision": revision,
            "lane": "weekly",
            "sources": [source],
            "signals": GitHubSignals(
                stars=100,
                suspect=suspect,
                suspect_reasons=["a", "b"] if suspect else [],
            ),
            "digest_only": digest,
            "changes": [
                ReleaseChange(
                    text="오류 수정",
                    kind="fix",
                    claim_ids=[template.claims[0].claim_id],
                )
            ]
            if digest
            else [],
        }
    )


@pytest.fixture
def stars(tmp_path):
    def write(day, values):
        path = tmp_path / f"state/stars/{day}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values))

    return write


def collect(tmp_path, monkeypatch, cards, **options):
    briefing = SimpleNamespace(date=date(2026, 12, 3), cards=cards)
    monkeypatch.setattr(weekly, "_briefings", lambda *_: [briefing])
    return weekly.collect(tmp_path, None, DAY, **options)


def test_covered_week_is_the_previous_iso_week():
    assert weekly.covered_week(date(2026, 12, 7))[0] == "2026-W49"  # Monday
    assert weekly.covered_week(date(2026, 12, 13))[0] == "2026-W49"  # Sunday
    week, start, end = weekly.covered_week(DAY)
    assert (week, start, end) == ("2026-W49", date(2026, 11, 30), date(2026, 12, 6))


def test_weekly_uses_current_snapshot_delta(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 100, "org/b": 100})
    stars("2026-12-09", {"org/a": 2600, "org/b": 300})
    _, _, _, rising, _, _ = collect(
        tmp_path, monkeypatch, [card("b", repo="org/b"), card("a", repo="org/a")]
    )
    assert [(row["card"].card_id, row["pick"].delta_7d) for row in rising] == [
        ("card_a", 2500),
        ("card_b", 200),
    ]


def test_star_history_matches_delta_and_days(tmp_path, monkeypatch, stars):
    monkeypatch.setattr(weekly, "MIN_RISING_STARS", 0)
    stars("2026-12-06", {"org/a": 100})
    stars("2026-12-07", {"org/b": 5})
    stars("2026-12-08", {"org/a": 250})
    stars("2026-12-09", {"org/a": 400, "org/b": 9})
    stars("2026-12-03", {"org/c": 7})
    _, _, _, rising, _, _ = collect(
        tmp_path,
        monkeypatch,
        [card(key, repo=f"org/{key}") for key in ("a", "b", "c")],
    )
    picks = {row["card"].card_id: row["pick"] for row in rising}
    assert picks["card_a"].star_history == [100, 250, 400]
    assert (picks["card_a"].delta_7d, picks["card_a"].delta_days) == (300, 3)
    assert (picks["card_b"].star_history, picks["card_b"].delta_days) == ([5, 9], 2)
    assert "card_c" not in picks  # One measurement is not a trend.


def test_weak_signals_are_not_candidates(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 19072, "org/b": 100})
    stars("2026-12-09", {"org/a": 19171, "org/b": 200})
    points = {"https://github.com/org/a": 99, "https://github.com/org/b": 100}
    lookup = SimpleNamespace(reaction=lambda url: {"hn_points": points[str(url)]})
    _, _, _, rising, discussed, _ = collect(
        tmp_path,
        monkeypatch,
        [card("a", repo="org/a"), card("b", repo="org/b")],
        lookup=lookup,
    )
    assert [row["card"].card_id for row in rising] == ["card_b"]
    assert [row["card"].card_id for row in discussed] == ["card_b"]


def test_an_item_appears_in_one_section_only(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 100, "org/b": 100})
    stars("2026-12-09", {"org/a": 900, "org/b": 101})
    lookup = SimpleNamespace(reaction=lambda url: {"hn_points": 300})
    result = collect(
        tmp_path,
        monkeypatch,
        [card("a", repo="org/a"), card("b", repo="org/b")],
        lookup=lookup,
    )

    def call_agent(*_, **__):
        return weekly.ChiefWeekly(
            rising=[{"card_id": "card_a", "reason": "좋다"}],
            discussed=[
                {"card_id": "card_a", "reason": "좋다"},
                {"card_id": "card_b", "reason": "좋다"},
            ],
            digest=[],
        )

    chosen = weekly.edit(
        None, *result[3:], call_agent=call_agent, count=lambda *_: 1, limit=10
    )
    for rising, discussed, _ in (chosen, weekly.fallback(*result[3:])):
        assert [pick.card_id for pick in rising] == ["card_a"]
        assert [pick.card_id for pick in discussed] == ["card_b"]


def test_weekly_items_carry_display_fields(tmp_path, monkeypatch, stars):
    stars("2026-12-08", {"org/a": 100})
    stars("2026-12-09", {"org/a": 400})
    source = card("a", repo="org/a")
    long_text = source.what[0].model_copy(update={"text": "Map<K, V> " * 60})
    source = source.model_copy(update={"what": [long_text]})
    _, _, _, rising, _, changed = collect(
        tmp_path, monkeypatch, [source, card("b", repo="org/b", digest=True)]
    )
    digest = weekly._group(changed)
    pick = rising[0]["pick"]
    assert (pick.title, pick.what) == (source.title_ko, source.what[0].text)
    assert str(pick.url) == "https://github.com/org/a"
    assert [str(url) for url in digest[0].urls] == ["https://github.com/org/b"]


def test_weekly_fallback_excludes_suspect(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 100, "org/b": 100})
    stars("2026-12-09", {"org/a": 5000, "org/b": 300})
    result = collect(
        tmp_path,
        monkeypatch,
        [card("a", repo="org/a", suspect=True), card("b", repo="org/b")],
    )
    rising, _, _ = weekly.fallback(*result[3:])
    assert [pick.card_id for pick in rising] == ["card_b"]


def test_exposed_items_need_a_loud_signal_to_reappear(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 100, "org/b": 100})
    stars("2026-12-09", {"org/a": 1200, "org/b": 300})
    ledger = exposure.record(
        exposure.empty(),
        lane="daily",
        edition="2026-12-03",
        day=date(2026, 12, 3),
        items=[("event_a", "today", 1), ("event_b", "today", 1)],
    )
    _, _, _, rising, _, _ = collect(
        tmp_path,
        monkeypatch,
        [card("a", repo="org/a"), card("b", repo="org/b")],
        ledger=ledger,
    )
    assert [(row["card"].card_id, row["pick"].reappear) for row in rising] == [
        ("card_a", True)
    ]


def test_digest_groups_fix_only_releases_by_product(tmp_path, monkeypatch):
    _, _, _, rising, _, changed = collect(
        tmp_path,
        monkeypatch,
        [card("a", repo="org/a", digest=True), card("b", repo="org/a", digest=True)],
    )
    assert rising == []
    assert [(group.product, group.card_ids) for group in weekly._group(changed)] == [
        ("org/a", ["card_a", "card_b"])
    ]


def release(key, *urls, lane="daily", changes=(), tags=("Tool",)):
    base = card(key)
    source = base.sources[0]
    return base.model_copy(
        update={
            "lane": lane,
            "tags": list(tags),
            "sources": [source.model_copy(update={"url": url}) for url in urls],
            "changes": [
                ReleaseChange(
                    text=text, kind="new_feature", claim_ids=[base.claims[0].claim_id]
                )
                for text in changes
            ],
        }
    )


def test_digest_collects_changes_from_every_lane(tmp_path, monkeypatch):
    cards = [
        release(
            "a",
            "https://learn.chatgpt.com/docs/changelog",
            "https://github.com/openai/codex/releases/tag/v1",
            changes=["기능 추가"],
            tags=["Codex"],
        ),
        # No change list, but a changelog link; the tag names the same tool.
        release("b", "https://example.com/changelog", tags=["Codex CLI"]),
        release(
            "c", "https://github.com/org/new-tool", lane="weekly", changes=["공개"]
        ),
        release("d", "https://example.com/post"),
    ]
    changed = collect(tmp_path, monkeypatch, cards)[5]
    [group] = weekly._group(changed)
    assert (group.product, group.card_ids) == ("openai/codex", ["card_a", "card_b"])
    assert group.changes == ["기능 추가", cards[1].what[0].text.strip()[:200]]
    assert weekly._group(changed, without={"card_a"})[0].card_ids == ["card_b"]


def test_digest_keeps_the_busiest_products(tmp_path, monkeypatch):
    cards = [
        release(f"{n:02}", f"https://github.com/org/t{n:02}/releases", changes=["하나"])
        for n in range(101)
    ]
    cards.append(
        release("big", "https://github.com/org/z/releases", changes=["하나", "둘"])
    )
    groups = weekly._group(collect(tmp_path, monkeypatch, cards)[5])
    assert len(groups) == 100 and groups[0].product == "org/z"


def test_a_later_link_needs_a_matching_tag():
    mixed = release(
        "a",
        "https://vercel.com/changelog/sdk",
        "https://github.com/anthropics/claude-code/releases/tag/v1",
        tags=["CVE-2026-1", "Vercel"],
    )
    assert weekly._product(mixed) == ("Vercel", False)


def test_the_tag_that_opens_the_title_names_the_product():
    topic = release("a", "https://example.com/changelog", tags=["SSRF", "context-mode"])
    topic = topic.model_copy(update={"title_ko": "context-mode의 SSRF 수정"})
    assert weekly._product(topic) == ("context-mode", False)


def test_fit_trims_digest_detail_before_candidates():
    payload = {"rising": [1], "discussed": [2], "digest": [{"changes": ["긴 글"]}]}
    weekly._fit(payload, "", lambda _, p: 2 if p["digest"][0]["changes"] else 1, 1)
    assert payload == {"rising": [1], "discussed": [2], "digest": [{"changes": []}]}


def test_try_command_requires_quote(tmp_path, monkeypatch, stars):
    stars("2026-12-02", {"org/a": 100})
    stars("2026-12-09", {"org/a": 900})
    result = collect(tmp_path, monkeypatch, [card("a", repo="org/a")])
    quoted = base_card().claims[0].text
    answers = iter(
        [
            {"card_id": "card_a", "reason": "좋다", "try_command": quoted},
            {"card_id": "card_a", "reason": "좋다", "try_command": "npx made-up"},
        ]
    )

    def call_agent(evaluator, role, instructions, payload, output_type, *, lane):
        assert (role, lane) == ("chief", "weekly")
        return output_type(rising=[next(answers)], discussed=[], digest=[])

    options = {"call_agent": call_agent, "count": lambda *_: 0, "limit": 1}
    evaluator = SimpleNamespace(last_failure=None)
    first = weekly.edit(evaluator, *result[3:], **options)[0]
    second = weekly.edit(evaluator, *result[3:], **options)[0]
    assert first[0].try_command == quoted
    assert second[0].try_command is None


def test_weekly_chief_failure_raises_reason(tmp_path, monkeypatch):
    evaluator = SimpleNamespace(last_failure="budget")
    with pytest.raises(ValueError, match="budget"):
        weekly.edit(
            evaluator,
            [],
            [],
            [],
            call_agent=lambda *a, **k: None,
            count=lambda *_: 0,
            limit=1,
        )


def cli(data, config, *args):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "radar",
            "run",
            *args,
            "--data",
            str(data),
            "--merge-config",
            str(config),
        ],
        cwd=ROOT,
        env=os.environ,
        capture_output=True,
        text=True,
        check=False,
    )


def test_publish_lanes_is_disabled_then_publishes_once(tmp_path, monkeypatch):
    data, config = tmp_path / "data", tmp_path / "config"
    shutil.copytree(ROOT / "config", config)

    def switch(value):
        path = config / "pipeline.yaml"
        text, count = re.subn(
            r"(?m)^lanes:\n  enabled: \w+$",
            f"lanes:\n  enabled: {value}",
            path.read_text(),
        )
        assert count == 1
        path.write_text(text)

    switch("false")
    for day in ("2026-11-30", "2026-12-02", "2026-12-07"):
        assert cli(data, config, "--no-llm", "--date", day).returncode == 0

    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    run = cli(data, config, "--publish-lanes", "--no-llm", "--date", "2026-12-08")
    assert run.returncode == 0 and "Weekly edition: disabled" in run.stdout
    assert not output.exists()

    switch("true")
    run = cli(data, config, "--publish-lanes", "--no-llm", "--date", "2026-12-08")
    assert run.returncode == 0 and "Weekly edition: fallback" in run.stdout, run.stderr
    key = "editorial/weekly/2026-W49.json"
    edition = json.loads((data / key).read_bytes())
    assert edition["fallback"] is True and edition["week"] == "2026-W49"
    manifest = json.loads((data / "editorial/manifest.json").read_bytes())
    assert key in manifest["files"]

    assert output.read_text() == "week=2026-W49\n"
    message = build_weekly_payload(data, "2026-W49", page_url="https://x.test/r")
    assert message["embeds"][0]["url"] == "https://x.test/r/#week/2026-W49"
    assert build_weekly_payload(data, "2026-W01") is None

    output.unlink()
    again = cli(data, config, "--publish-lanes", "--no-llm", "--date", "2026-12-09")
    assert "Weekly edition: exists" in again.stdout
    assert not output.exists()
    validate = subprocess.run(
        [
            sys.executable,
            "-m",
            "radar",
            "validate-data",
            "--strict",
            "--data",
            str(data),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert validate.returncode == 0, validate.stdout


def history(last, before, *, repo="org/a"):
    """Snapshots 14 and 7 days ago and today, giving these two weekly gains."""
    return {
        DAY - timedelta(days=14): {repo: 1000},
        DAY - timedelta(days=7): {repo: 1000 + before},
        DAY: {repo: 1000 + before + last},
    }


def introduced(age, *cards):
    return SimpleNamespace(date=DAY - timedelta(days=age), cards=cards)


@pytest.mark.parametrize(
    ("last", "before", "selected"),
    [(299, 0, False), (300, 0, True), (600, 300, True), (599, 300, False)],
)
def test_resurging_needs_the_floor_and_double_the_week_before(last, before, selected):
    briefings = [introduced(20, card("a", repo="org/a"))]
    found = weekly.resurging(briefings, DAY, history(last, before))
    assert bool(found) is selected


@pytest.mark.parametrize("missing", [0, 7, 14])
def test_resurging_needs_both_weeks_of_records(missing):
    snapshots = history(900, 0)
    del snapshots[DAY - timedelta(days=missing)]
    briefings = [introduced(20, card("a", repo="org/a"))]
    assert weekly.resurging(briefings, DAY, snapshots) == []


def test_resurging_window_counts_from_the_first_introduction():
    one = card("a", repo="org/a")
    snapshots = history(900, 100)
    [item] = weekly.resurging([introduced(56, one)], DAY, snapshots)
    assert (item.repo, item.first_seen) == ("org/a", DAY - timedelta(days=56))
    assert (item.stars_then, item.stars) == (100, 2000)
    assert (item.delta_7d, item.prev_delta_7d) == (900, 100)
    assert weekly.resurging([introduced(57, one)], DAY, snapshots) == []
    # A later card does not make an old tool new again.
    later = [introduced(3, card("b", repo="org/a")), introduced(57, one)]
    assert weekly.resurging(later, DAY, snapshots) == []


@pytest.mark.parametrize(("first_day", "selected"), [(29, True), (30, False)])
def test_resurging_needs_an_introduction_before_the_covered_week(first_day, selected):
    range_start = weekly.covered_week(DAY)[1]
    assert range_start == date(2026, 11, 30)
    age = (DAY - date(2026, 11, first_day)).days
    briefings = [introduced(age, card("a", repo="org/a"))]
    assert bool(weekly.resurging(briefings, DAY, history(900, 0))) is selected


def measured(points):
    """Snapshots given as {days back: stars}."""
    return {DAY - timedelta(days=back): {"org/a": n} for back, n in points.items()}


@pytest.mark.parametrize(
    ("points", "expected"),
    [
        # Six days then eight: 100 a day against 50 a day, exactly double.
        ({0: 1000, 6: 400, 14: 0}, (700, 350)),
        ({0: 1000, 6: 400, 14: -1}, None),
        # The floor is 300 over seven days: 258 in six is enough, 257 is not.
        ({0: 258, 6: 0, 14: 0}, (301, 0)),
        ({0: 257, 6: 0, 14: 0}, None),
        # Eight days need 343.
        ({0: 343, 8: 0, 14: 0}, (300, 0)),
        ({0: 342, 8: 0, 14: 0}, None),
        # Today and two weeks ago may each be a day off.
        ({1: 900, 7: 0, 15: 0}, (1050, 0)),
        ({0: 900, 7: 0, 13: 0}, (900, 0)),
        # The exact day wins over its neighbours; a tie takes the older one.
        ({0: 900, 6: 800, 7: 0, 14: 0}, (900, 0)),
        ({0: 800, 6: 700, 8: 0, 14: 0}, (700, 0)),
        # Two days off is too far.
        ({0: 900, 9: 0, 14: 0}, None),
        ({0: 900, 7: 0, 16: 0}, None),
        ({2: 900, 7: 0, 14: 0}, None),
    ],
)
def test_resurging_reads_a_neighbouring_snapshot(points, expected):
    briefings = [introduced(20, card("a", repo="org/a"))]
    found = weekly.resurging(briefings, DAY, measured(points))
    gains = [(item.delta_7d, item.prev_delta_7d) for item in found]
    assert gains == ([expected] if expected else [])


def test_resurging_skips_featured_and_suspect_and_keeps_the_top_three():
    briefing = introduced(20, *(card(n, repo=f"org/{n}") for n in "abcde"))
    snapshots = {}
    for offset, name in enumerate("abcde"):
        for when, counts in history(900 - offset, 0, repo=f"org/{name}").items():
            snapshots.setdefault(when, {}).update(counts)

    def picked(briefings, **skip):
        found = weekly.resurging(briefings, DAY, snapshots, **skip)
        return [item.card_id for item in found]

    assert picked([briefing]) == ["card_a", "card_b", "card_c"]
    assert picked([briefing], skip_repos={"org/a"}, skip_cards={"card_b"}) == [
        "card_c",
        "card_d",
        "card_e",
    ]
    flagged = introduced(2, card("z", repo="org/a", suspect=True))
    assert picked([briefing, flagged]) == ["card_b", "card_c", "card_d"]


def test_published_w50_still_validates():
    raw = (ROOT / "data/editorial/weekly/2026-W50.json").read_bytes()
    assert weekly.EditionWeeklyV1.model_validate_json(raw).resurging == []


@pytest.mark.parametrize("already_rising", [False, True])
def test_publish_lists_resurging_tools(tmp_path, monkeypatch, already_rising):
    data = tmp_path / "data"
    # The real W51 edition is published by now; this test builds its own.
    shutil.copytree(
        ROOT / "data", data, ignore=shutil.ignore_patterns("stars", "2026-W51.json")
    )
    manifest = data / weekly.EDITORIAL_MANIFEST
    entries = json.loads(manifest.read_bytes())
    entries["files"].pop(weekly.weekly_path("2026-W51"), None)
    manifest.write_text(json.dumps(entries))
    day = date(2026, 12, 24)
    briefing = load_briefing((data / "briefings/2026-12-10.json").read_bytes())
    one = next(
        item
        for item in briefing.cards
        if isinstance(item, ResearchCard)
        and weekly._repo(item)
        and not (item.signals and item.signals.suspect)
    )
    repo = weekly._repo(one)
    (data / "state/stars").mkdir()
    for back, count in ((14, 1000), (7, 1000), (0, 1900)):
        path = data / f"state/stars/{day - timedelta(days=back)}.json"
        path.write_text(json.dumps({repo: count}))
    if already_rising:
        real = weekly.collect

        def with_candidate(*args, **kwargs):
            week, start, end, _, discussed, changed = real(*args, **kwargs)
            pick = weekly.WeeklyPickV1(card_id=one.card_id, suspect=True)
            rising = [{"card": one, "pick": pick}]
            return week, start, end, rising, discussed, changed

        monkeypatch.setattr(weekly, "collect", with_candidate)

    assert weekly.publish_weekly(data, day, config=ROOT / "config") == "fallback"
    edition = json.loads((data / "editorial/weekly/2026-W51.json").read_bytes())
    listed = [item["repo"] for item in edition["resurging"]]
    assert listed == ([] if already_rising else [repo])
    message = build_weekly_payload(data, "2026-W51", page_url="https://x.test/r")
    titles = [embed["title"] for embed in message["embeds"]]
    assert ("다시 뜨는 도구" in titles) is not already_rising
