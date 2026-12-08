import json

from radar.http import FetchError, Response
from radar.research_gate import credibility
from radar.research_select import ResearchSettings

SETTINGS = ResearchSettings(
    official_sites=["openai.com"],
    official_github_owners=["OpenAI"],
    trusted_sites=["simonwillison.net"],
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


def test_lookalike_and_user_forum_hosts_are_not_listed():
    assert allow("https://evilopenai.com/x") is False
    assert allow("https://community.openai.com/t/1") is False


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
