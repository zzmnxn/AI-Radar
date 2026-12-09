import json
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

from radar.discover.github import GitHubSettings, discover_github, star_delta
from radar.http import Response

DAY = date(2026, 12, 9)
README = b"# Tool\n\nA tool that connects local editors to a model context server.\n\n## Install\n\nFollow the setup guide."


def response(url, body, *, status=200, **headers):
    return Response(
        url,
        status,
        headers,
        body if isinstance(body, bytes) else json.dumps(body).encode(),
    )


def repo(name, stars, forks=1):
    return {
        "full_name": name,
        "stargazers_count": stars,
        "forks_count": forks,
        "created_at": "2026-12-05T00:00:00Z",
    }


def test_new_repo_query_window_and_daily_cap():
    calls = []

    def fetch(url, **_):
        calls.append(url)
        if urlsplit(url).path == "/search/repositories":
            return response(
                url,
                {
                    "total_count": 2,
                    "items": [repo("org/one", 500), repo("org/two", 100)],
                },
            )
        return response(url, README)

    result = discover_github(
        DAY,
        fetch,
        None,
        GitHubSettings(queries=["topic:mcp"], max_findings=1),
        history={DAY - timedelta(days=7): {"org/one": 499, "org/two": 75}},
    )
    query = parse_qs(urlsplit(calls[0]).query)["q"][0]
    assert "created:2026-12-02..2026-12-09" in query
    assert "stars:>=50" in query
    assert result.snapshot == {"org/one": 500, "org/two": 100}
    [finding] = result.findings
    assert str(finding.original_url) == "https://github.com/org/two"
    assert finding.signals.delta_7d == 25
    assert finding.signals.delta_days == 7


def test_delta_cold_start_reports_measured_span():
    assert star_delta(
        DAY, "org/repo", 80, {DAY - timedelta(days=3): {"org/repo": 60}}
    ) == (20, 3)
    assert star_delta(DAY, "org/repo", 80, {}) == (None, None)


def test_rate_limit_keeps_partial_snapshot():
    def fetch(url, **_):
        if "topic%3Afirst" in url:
            return response(url, {"total_count": 1, "items": [repo("org/one", 100)]})
        return response(url, {}, status=429)

    result = discover_github(
        DAY, fetch, None, GitHubSettings(queries=["topic:first", "topic:second"])
    )
    assert result.rate_limited
    assert result.snapshot == {"org/one": 100}


def test_readme_quote_passes_existing_verifier():
    from datetime import UTC, datetime

    from radar.enrich import README_TYPES, enrich
    from radar.models import RawItem
    from radar.research_verify import _check

    def fetch(url, **options):
        if "/search/" in url:
            return response(url, {"total_count": 1, "items": [repo("org/one", 500)]})
        assert url.endswith("/repos/org/one/readme")
        assert options["accept"] == README_TYPES
        return response(url, README, **{"content-type": next(iter(README_TYPES))})

    result = discover_github(DAY, fetch, None, GitHubSettings(queries=["topic:mcp"]))
    [finding] = result.findings
    now = datetime(2026, 12, 9, tzinfo=UTC)
    doc = enrich(
        RawItem(
            item_id="test-radar-readme",
            source_id="test",
            source_class="official",
            url=finding.original_url,
            canonical_url=finding.original_url,
            title=finding.title,
            first_seen_at=now,
        ),
        now=now,
        fetch=fetch,
    )
    status, judge_row = _check(finding.claims[0], doc)
    assert status is None
    assert judge_row["quote"] == finding.what


def test_known_repo_attaches_signal_only_and_watch_is_batched():
    queries = []

    def fetch(url, **_):
        assert "/search/" in url
        return response(url, {"total_count": 1, "items": [repo("org/known", 100)]})

    def graphql(payload, token):
        assert token == "fake-token"
        query = json.loads(payload)["query"]
        queries.append(query)
        return response("", {"data": {"r0": {"isPrivate": False, "stargazerCount": 5}}})

    result = discover_github(
        DAY,
        fetch,
        "fake-token",
        GitHubSettings(queries=["topic:mcp"]),
        known_repos={"org/known"},
        watch=[f"org/tool-{i}" for i in range(51)],
        graphql=graphql,
    )
    assert [query.count(":repository(") for query in queries] == [50, 1]
    assert "org/known" in result.signals and not result.findings
    assert result.snapshot["org/tool-50"] == 5


def test_suspect_needs_two_signals():
    def fetch(url, **_):
        if "/search/" in url:
            return response(
                url,
                {
                    "total_count": 2,
                    "items": [repo("org/one", 500), repo("org/two", 500, 8)],
                },
            )
        return response(url, README)

    result = discover_github(DAY, fetch, None, GitHubSettings(queries=["topic:mcp"]))
    assert result.signals["org/one"].suspect
    assert result.signals["org/one"].suspect_reasons == [
        "low_forks_or_single_contributor",
        "thin_readme",
    ]
    assert not result.signals["org/two"].suspect


def test_prune_stars_after_90_days_keeps_month_end(tmp_path):
    from radar.prune import prune

    directory = tmp_path / "state/stars"
    directory.mkdir(parents=True)
    names = ["2026-08-30.json", "2026-08-31.json", "2026-09-10.json", "2026-12-09.json"]
    for name in names:
        (directory / name).write_text("{}")
    prune(tmp_path, DAY)
    assert {path.name for path in directory.iterdir()} == set(names[1:])


def test_large_search_window_is_split_within_request_cap():
    queries = []

    def fetch(url, **_):
        query = parse_qs(urlsplit(url).query)["q"][0]
        queries.append(query)
        return response(
            url, {"total_count": 1001 if len(queries) == 1 else 0, "items": []}
        )

    discover_github(
        DAY,
        fetch,
        None,
        GitHubSettings(queries=["topic:mcp"], max_search_calls=3),
    )
    assert [query.split("created:")[1].split()[0] for query in queries] == [
        "2026-12-02..2026-12-09",
        "2026-12-02..2026-12-05",
        "2026-12-06..2026-12-09",
    ]


def test_readme_paragraph_skips_language_switch_and_html():
    from radar.discover.github import _readme_paragraph

    readme = (
        "English · [简体中文](README_zh.md)\n\n"
        "**English** | [O'zbekcha](README.uz.md) | [Русский](README.ru.md)\n\n"
        'alt="logo for the project, shown at the top of the page" width=200\n\n'
        "A local tool that lets coding agents share one terminal session safely.\n"
    )
    assert _readme_paragraph(readme) == (
        "A local tool that lets coding agents share one terminal session safely."
    )
