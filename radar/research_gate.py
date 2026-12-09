"""Sort originals into trusted, unlisted and rejected.

Listed sources and real outside reaction are trusted. Personal posts, reprints,
user threads and small repositories without reaction are rejected. Anything else
is unlisted: published, but ranked down. The agents' claimed status plays no part.
"""

import json
import os
import sys
from urllib.parse import quote, urlencode, urlsplit

from .enrich import JSON_TYPES
from .http import FetchError, safe_get
from .normalize import canonical_url

# Anyone can post here, even under an official domain, so the list does not vouch.
USER_SUBDOMAINS = ("community.", "discuss.", "forum.", "forums.")
# Threads anyone can open inside a repository; owner and stars do not vouch for them.
USER_THREADS = ("issues", "discussions")
GOVERNMENT = (".gov", ".gc.ca", ".go.kr", ".gov.uk")
UNLISTED = "unlisted"
HN_API = "https://hn.algolia.com/api/v1"


def _on(host, sites):
    return any(host == site or host.endswith(f".{site}") for site in sites)


def credibility(settings, *, get=safe_get):
    """Return allow(url): True, UNLISTED, False, or None when a lookup failed.

    allow.reaction(url) gives the stars and Hacker News points of a URL.
    """
    owners = {name.lower() for name in settings.official_github_owners}
    sites = (*settings.official_sites, *settings.trusted_sites)
    cache = {}

    def read(url, **options):
        response = get(url, accept=JSON_TYPES, **options)
        if response.status == 404:
            return {}
        if response.status != 200:
            raise FetchError("http_error", response.status)
        return json.loads(response.body)

    def stars(owner, repo):
        path = f"{quote(owner)}/{quote(repo)}"
        token = os.environ.get("GITHUB_TOKEN")
        data = read(f"https://api.github.com/repos/{path}", github_token=token)
        return data.get("stargazers_count", 0)

    def points(url):
        parts = urlsplit(url)
        if parts.hostname == "news.ycombinator.com":
            item = parts.query.removeprefix("id=")
            return read(f"{HN_API}/items/{item}").get("points") or 0 if item else 0
        query = urlencode(
            dict(query=url, restrictSearchableAttributes="url", tags="story")
        )
        target = canonical_url(url)
        return max(
            (
                hit.get("points") or 0
                for hit in read(f"{HN_API}/search?{query}").get("hits", [])
                if hit.get("url") and canonical_url(hit["url"]) == target
            ),
            default=0,
        )

    def merged(owner, repo, number):
        path = f"{quote(owner)}/{quote(repo)}/pulls/{quote(number)}"
        token = os.environ.get("GITHUB_TOKEN")
        data = read(f"https://api.github.com/repos/{path}", github_token=token)
        return bool(data.get("merged_at"))

    def locate(url):
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").removeprefix("www.")
        path = [p for p in parts.path.split("/") if p]
        # Files and API responses of a repository are judged as that repository.
        if host == "raw.githubusercontent.com":
            return "github.com", path[:2]
        if host == "api.github.com" and path[:1] == ["repos"]:
            return "github.com", path[1:3]
        return host, path

    def check(url):
        host, path = locate(url)
        forum = host.startswith(USER_SUBDOMAINS)
        if not forum and (_on(host, sites) or host.endswith(GOVERNMENT)):
            return True
        tests = []
        fallback = UNLISTED
        if host == "github.com":
            fallback = False
            thread = path[2:3] and path[2] in USER_THREADS
            if path and not thread:
                official = path[0] == "advisories" or path[0].lower() in owners

                def popular():
                    return official or stars(*path[:2]) >= settings.min_stars

                if path[2:3] == ["pull"] and len(path) > 3:
                    tests.append(lambda: merged(*path[:2], path[3]) and popular())
                elif official:
                    return True
                elif len(path) > 1:
                    tests.append(popular)
        elif _on(host, (*settings.personal_sites, *settings.reprint_sites)):
            fallback = False
        elif host == "news.ycombinator.com":
            fallback = False
        tests.append(lambda: points(url) >= settings.min_hn_points)
        unknown = False
        for passes in tests:
            try:
                if passes():
                    return True
            except (FetchError, ValueError) as error:
                print(f"credibility lookup failed: {error}", file=sys.stderr)
                unknown = True
        # An unlisted page does not depend on the lookup to be kept.
        return None if unknown and fallback is False else fallback

    def allow(url):
        url = str(url)
        if url not in cache:
            cache[url] = check(url)
        return cache[url]

    def reaction(url):
        url = str(url)
        host, path = locate(url)
        found = {}
        lookups = {"hn_points": lambda: points(url)}
        # Stars say something only when the repository itself is the news.
        if host == "github.com" and len(path) == 2 and path[0] != "advisories":
            lookups["stars"] = lambda: stars(*path[:2])
        for name, value in lookups.items():
            try:
                found[name] = value()
            except (FetchError, ValueError) as error:
                print(f"reaction lookup failed: {error}", file=sys.stderr)
        return found

    allow.reaction = reaction
    return allow
