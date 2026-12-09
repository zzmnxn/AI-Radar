import json

from radar.http import FetchError, Response
from radar.research_gate import UNLISTED, credibility
from radar.research_select import ResearchSettings
from radar.research_slice import _credible

from test_research_verify import claim, event

SETTINGS = ResearchSettings(
    official_sites=["openai.com"],
    official_github_owners=["OpenAI"],
    trusted_sites=["simonwillison.net"],
    personal_sites=["dev.to", "github.io", "gist.github.com"],
    reprint_sites=["windowsforum.com"],
)


def api(stars=0, points=0, hit="https://dev.to/a/post", calls=None):
    def get(url, **_):
        if calls is not None:
            calls.append(url)
        if "api.github.com" in url:
            body = {"stargazers_count": stars}
        elif "/items/" in url:
            body = {"points": points}
        else:
            body = {"hits": [{"url": hit, "points": points}]}
        return Response(url, 200, {}, json.dumps(body).encode(), ())

    return get


def allow(url, **kwargs):
    return credibility(SETTINGS, get=api(**kwargs))(url)


def test_listed_sources_pass_without_a_lookup():
    calls = []
    for url in (
        "https://openai.com/index/x",
        "https://developers.openai.com/codex",
        "https://simonwillison.net/2026/x",
        "https://github.com/openai/brand-new",
        "https://github.com/advisories/GHSA-xxxx",
    ):
        assert allow(url, calls=calls) is True, url
    assert calls == []


def test_unlisted_sites_are_kept_apart_from_rejected_ones():
    for url in (
        "https://evilopenai.com/x",
        "https://community.openai.com/t/1",
        "https://dbeaver.com/news",
    ):
        assert allow(url) == UNLISTED, url
    for url in (
        "https://dev.to/a/b",
        "https://someone.github.io/post",
        "https://gist.github.com/a/b",
        "https://windowsforum.com/news/x",
    ):
        assert allow(url) is False, url


def test_government_sites_pass():
    for url in ("https://www.cyber.gc.ca/en/x", "https://www.ic3.gov/PSA"):
        assert allow(url) is True, url


def test_merged_pull_request_of_a_credible_repository_passes():
    def get(url, **_):
        if "/pulls/" in url:
            body = {"merged_at": "2026-12-01T00:00:00Z" if url.endswith("/1") else None}
        elif "api.github.com" in url:
            body = {"stargazers_count": 500}
        else:
            body = {"hits": []}
        return Response(url, 200, {}, json.dumps(body).encode(), ())

    check = credibility(SETTINGS, get=get)
    assert check("https://github.com/someone/tool/pull/1") is True
    assert check("https://github.com/someone/tool/pull/2") is False


def test_reaction_reports_stars_and_points():
    check = credibility(
        SETTINGS, get=api(stars=7, points=3, hit="https://github.com/a/b")
    )
    assert check.reaction("https://github.com/a/b") == {"stars": 7, "hn_points": 3}
    # A release of a big project is not news about the project's popularity.
    assert "stars" not in check.reaction("https://github.com/a/b/releases/tag/v1")


def test_star_boundary():
    assert allow("https://github.com/someone/tool", stars=99) is False
    assert allow("https://github.com/someone/tool/releases/tag/v1", stars=100) is True


def test_hacker_news_boundary_needs_the_same_url():
    url = "https://dev.to/a/post"
    assert allow(url, points=49) is False
    assert allow(url, points=50) is True
    assert allow(url, points=500, hit="https://dev.to/a/other") is False
    assert allow("https://news.ycombinator.com/item?id=1", points=50) is True


def test_failed_lookup_is_unknown_and_cached():
    calls = []

    def get(url, **_):
        calls.append(url)
        raise FetchError("timeout")

    check = credibility(SETTINGS, get=get)
    assert check("https://github.com/someone/tool") is None
    assert check("https://github.com/someone/tool") is None
    assert len(calls) == 2  # stars, then Hacker News; the second call is cached


def test_user_threads_need_their_own_reaction():
    for url in (
        "https://github.com/openai/codex/issues/1",
        "https://github.com/someone/tool/discussions/2",
    ):
        assert allow(url, stars=1000) is False, url
    url = "https://github.com/openai/codex/issues/1"
    assert allow(url, points=50, hit=url) is True


def test_raw_and_api_github_urls_count_as_the_repository():
    for url in (
        "https://raw.githubusercontent.com/openai/codex/main/README.md",
        "https://api.github.com/repos/openai/codex/releases/tags/v1",
    ):
        assert allow(url) is True, url


def test_what_must_rest_on_a_credible_source_too():
    official = "https://openai.com/index/x"
    check = credibility(SETTINGS, get=api())

    def results(*claims):
        item = event(*claims)
        item.members[0].finding.original_url = official
        kept, dropped = _credible([item], check)
        return len(kept), [reason for _, reason in dropped]

    blog = "https://dev.to/a/post"
    assert results(claim(url=blog)) == (0, ["not_credible"])
    # Community talk may support other fields, and one credible `what` is enough.
    assert results(claim(url=blog), claim(url=official)) == (1, [])
    assert results(claim(url=official), claim("how", url=blog)) == (1, [])


def test_a_finding_without_a_what_claim_is_left_to_verification():
    check = credibility(SETTINGS, get=api())
    item = event(claim("how", url="https://openai.com/index/x"))
    item.members[0].finding.original_url = "https://openai.com/index/x"
    kept, dropped = _credible([item], check)
    assert (len(kept), dropped) == (1, [])
