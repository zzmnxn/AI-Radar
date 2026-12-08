"""Only credible originals are published: a listed source or real outside reaction.

The agents' own claimed status is untrusted and plays no part here.
"""

import json
import os
import sys
from urllib.parse import quote, urlencode, urlsplit

from .enrich import JSON_TYPES
from .http import FetchError, safe_get
from .normalize import canonical_url

# Anyone can post here, even under an official domain.
USER_SUBDOMAINS = ("community.", "discuss.", "forum.", "forums.")
# Threads anyone can open inside a repository; owner and stars do not vouch for them.
USER_THREADS = ("issues", "discussions", "pull")
HN_API = "https://hn.algolia.com/api/v1"


def _listed(host, sites):
    if host.startswith(USER_SUBDOMAINS):
        return False
    return any(host == site or host.endswith(f".{site}") for site in sites)


def credibility(settings, *, get=safe_get):
    """Return allow(url): True, False, or None when a lookup failed."""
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

    def check(url):
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".").removeprefix("www.")
        path = [p for p in parts.path.split("/") if p]
        # Files and API responses of a repository are judged as that repository.
        if host == "raw.githubusercontent.com":
            host, path = "github.com", path[:2]
        elif host == "api.github.com" and path[:1] == ["repos"]:
            host, path = "github.com", path[1:3]
        if _listed(host, sites):
            return True
        tests = []
        if (
            host == "github.com"
            and path
            and path[2:3] not in [[p] for p in USER_THREADS]
        ):
            if path[0] == "advisories" or path[0].lower() in owners:
                return True
            if len(path) > 1:
                tests.append(lambda: stars(*path[:2]) >= settings.min_stars)
        tests.append(lambda: points(url) >= settings.min_hn_points)
        unknown = False
        for passes in tests:
            try:
                if passes():
                    return True
            except (FetchError, ValueError) as error:
                print(f"credibility lookup failed: {error}", file=sys.stderr)
                unknown = True
        return None if unknown else False

    def allow(url):
        url = str(url)
        if url not in cache:
            cache[url] = check(url)
        return cache[url]

    return allow
