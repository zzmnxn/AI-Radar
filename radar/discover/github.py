"""Find new GitHub repositories and measure stars from daily observations."""

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import urlencode, urlsplit

import yaml
from pydantic import Field

from ..enrich import README_TYPES
from ..http import FetchError, github_graphql
from ..models import Contract, GitHubSignals
from ..research import ResearchFinding

API = "https://api.github.com"
JSON_TYPES = {"application/json"}
REPO = re.compile(r"[a-z0-9-]+/[a-z0-9_.-]+")
WINDOW = 7
WATCH_DAYS = 30
BATCH_SIZE = 50
SNAPSHOT_RETENTION = 90


class GitHubSettings(Contract):
    enabled: bool = True
    queries: list[str] = Field(default_factory=list)
    fixed_repos: list[str] = Field(default_factory=list)
    min_new_stars: int = Field(default=50, ge=1)
    max_watch: int = Field(default=500, ge=0, le=500)
    max_findings: int = Field(default=15, ge=0, le=15)
    max_search_calls: int = Field(default=20, ge=1, le=25)

    @classmethod
    def from_pipeline(cls, directory):
        document = yaml.safe_load(
            (directory / "pipeline.yaml").read_text(encoding="utf-8")
        )
        return cls.model_validate(document.get("discovery", {}).get("github", {}))


@dataclass
class DiscoveryResult:
    findings: list[ResearchFinding] = field(default_factory=list)
    snapshot: dict[str, int] = field(default_factory=dict)
    signals: dict[str, GitHubSignals] = field(default_factory=dict)
    discovered: set[str] = field(default_factory=set)
    rate_limited: bool = False
    errors: list[str] = field(default_factory=list)


def repo_key(url):
    try:
        parts = urlsplit(str(url))
        names = parts.path.strip("/").split("/")
        if parts.hostname == "raw.githubusercontent.com":
            repo = "/".join(names[:2])
        elif parts.hostname == "api.github.com" and names[:1] == ["repos"]:
            repo = "/".join(names[1:3])
        elif parts.hostname == "github.com":
            repo = "/".join(names[:2])
        else:
            return None
        repo = repo.lower()
        return repo if REPO.fullmatch(repo) else None
    except ValueError:
        return None


def star_delta(day, repo, stars, history):
    for offset in range(WINDOW, 0, -1):
        prior = history.get(day - timedelta(days=offset), {}).get(repo)
        if prior is not None:
            return stars - prior, offset
    return None, None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _age(day, value):
    try:
        age = (day - date.fromisoformat(value[:10])).days
        return age if age >= 0 else None
    except (TypeError, ValueError):
        return None


def _reasons(day, row, details, readme, contributors):
    reasons = []
    stars = row["stargazers_count"]
    age = _age(day, row.get("created_at"))
    commits = details.get("commits")
    if (
        age is not None
        and age <= 14
        and stars >= 1000
        and commits is not None
        and commits < 10
    ):
        reasons.append("young_low_commit_high_stars")
    forks = _count(row.get("forks_count"))
    if (forks is not None and forks * 200 < stars) or (
        contributors == 1 and details.get("issues") == 0
    ):
        reasons.append("low_forks_or_single_contributor")
    owner_age = _age(day, details.get("owner_created_at"))
    if owner_age is not None and owner_age < 30:
        reasons.append("young_owner")
    if readme is not None and (
        len(readme.strip()) < 500
        or not re.search(
            r"(?im)^\s*#+\s+.*(?:install|usage|setup|quick.?start|getting started|설치|사용)",
            readme,
        )
    ):
        reasons.append("thin_readme")
    description = row.get("description")
    if (
        row.get("archived")
        or row.get("is_template")
        or (isinstance(description, str) and "awesome list" in description.lower())
    ):
        reasons.append("archived_template_or_link_list")
    return reasons


def _readme_paragraph(readme):
    readme = re.sub(r"(?ms)^\s*(```|~~~).*?^\s*\1[^\n]*", "", readme)
    for block in re.split(r"\n\s*\n", readme):
        lines = [
            line
            for line in block.splitlines()
            if line.strip()
            and not line.lstrip().startswith(
                ("#", "[", "!", "<", ">", "```", "- ", "* ")
            )
        ]
        paragraph = " ".join(" ".join(lines).split())
        # Language switchers and HTML attributes are layout, not a description.
        if re.search(r"\]\([^)]*readme[^)]*\)", paragraph, re.I) or re.search(
            r"\b(?:alt|src|width|height)=", paragraph
        ):
            continue
        if len(paragraph) >= 20:
            return paragraph[:200]
    return None


def _graphql_fields(repos, fields):
    entries = []
    for index, repo in enumerate(repos):
        owner, name = (json.dumps(part) for part in repo.split("/"))
        entries.append(f"r{index}:repository(owner:{owner},name:{name}){{{fields}}}")
    return json.dumps({"query": "{" + " ".join(entries) + "}"}).encode()


def _candidate_rows(result, rows, day, settings, get, metadata, known_repos):
    def order(repo):
        signal = result.signals[repo]
        delta = signal.delta_7d
        return -(delta or 0), -signal.stars, repo

    candidates = sorted(rows.keys() - known_repos, key=order)[: settings.max_findings]
    details = metadata(candidates)
    for repo in candidates:
        text = get(f"/repos/{repo}/readme", "readme", accept=README_TYPES, raw=True)
        if text is None or (paragraph := _readme_paragraph(text)) is None:
            continue
        contributor_rows = None
        if details.get(repo, {}).get("issues") == 0:
            contributor_rows = get(
                f"/repos/{repo}/contributors?per_page=2", "contributors"
            )
        reasons = _reasons(
            day,
            rows[repo],
            details.get(repo, {}),
            text,
            len(contributor_rows) if isinstance(contributor_rows, list) else None,
        )
        signal = result.signals[repo].model_copy(
            update={"suspect": len(reasons) >= 2, "suspect_reasons": reasons}
        )
        result.signals[repo] = signal
        url = f"https://github.com/{repo}"
        result.findings.append(
            ResearchFinding(
                schema_version="radar-landing-v1",
                title=repo,
                original_url=url,
                what=paragraph,
                why="GitHub에서 새로 발견한 공개 저장소",
                claims=[
                    {
                        "field": "what",
                        "claim": paragraph,
                        "quote": paragraph,
                        "url": url,
                        "location": "README",
                    }
                ],
                importance={"level": 2},
                value_axes=["worth_watching"],
                agent_claimed_status="public_implementation",
                published_at=rows[repo].get("created_at"),
                lane_hint="weekly",
                signals=signal,
            )
        )


def discover_github(
    day,
    fetch,
    token,
    settings,
    *,
    history=None,
    watch=(),
    known_repos=(),
    graphql=github_graphql,
):
    result = DiscoveryResult()
    if not settings.enabled:
        return result
    history = history or {}
    rows = {}
    remaining = min(settings.max_search_calls, 25 if token else 9)

    def read(response, kind, *, raw=False):
        quota = response.headers.get("x-ratelimit-remaining")
        if response.status == 429 or (
            response.status == 403
            and (quota == "0" or "retry-after" in response.headers)
        ):
            result.rate_limited = True
            return None
        if response.status != 200 or response.body is None:
            result.errors.append(f"{kind}:http_{response.status}")
            return None
        if quota == "0" or "retry-after" in response.headers:
            result.rate_limited = True
        return (
            response.body.decode("utf-8", errors="replace")
            if raw
            else json.loads(response.body)
        )

    def get(path, kind, *, accept=JSON_TYPES, raw=False):
        if result.rate_limited:
            return None
        try:
            return read(
                fetch(API + path, accept=accept, github_token=token), kind, raw=raw
            )
        except (FetchError, ValueError, OSError):
            result.errors.append(f"{kind}:unavailable")
            return None

    def search(query, start, end, page=1):
        nonlocal remaining
        if remaining == 0 or result.rate_limited:
            return
        remaining -= 1
        qualifiers = f"created:{start}..{end} stars:>={settings.min_new_stars} is:public fork:false"
        params = urlencode(
            {
                "q": f"{query} {qualifiers}",
                "sort": "stars",
                "per_page": 100,
                "page": page,
            }
        )
        payload = get(f"/search/repositories?{params}", "search")
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return
        for row in payload["items"]:
            if not isinstance(row, dict):
                continue
            repo = str(row.get("full_name", "")).lower()
            stars = _count(row.get("stargazers_count"))
            if (
                REPO.fullmatch(repo)
                and stars is not None
                and stars >= settings.min_new_stars
            ):
                rows[repo] = row
        count = _count(payload.get("total_count")) or 0
        if payload.get("incomplete_results"):
            result.errors.append("search:incomplete_results")
        if count > 1000 and start < end:
            middle = start + (end - start) // 2
            search(query, start, middle)
            search(query, middle + timedelta(days=1), end)
        elif page * 100 < min(count, 1000) and payload["items"]:
            search(query, start, end, page + 1)

    for query in settings.queries:
        search(query, day - timedelta(days=WINDOW), day)
    result.discovered = set(rows)
    result.snapshot = {repo: row["stargazers_count"] for repo, row in rows.items()}

    def graph(repos, fields):
        if not repos or not token or result.rate_limited:
            return {}
        try:
            payload = read(graphql(_graphql_fields(repos, fields), token), "graphql")
        except (FetchError, ValueError, OSError):
            result.errors.append("graphql:unavailable")
            return {}
        if not isinstance(payload, dict):
            return {}
        errors = payload.get("errors") or []
        if errors:
            result.errors.append("graphql:partial")
            result.rate_limited |= any(
                isinstance(error, dict) and error.get("type") == "RATE_LIMITED"
                for error in errors
            )
        nodes = payload.get("data")
        if not isinstance(nodes, dict):
            return {}
        return {
            repo: node
            for i, repo in enumerate(repos)
            if isinstance(node := nodes.get(f"r{i}"), dict)
            and node.get("isPrivate") is False
        }

    watch_list = list(
        dict.fromkeys(
            repo
            for name in (*settings.fixed_repos, *watch)
            if REPO.fullmatch(repo := name.lower())
        )
    )[: settings.max_watch]
    watch_list = [repo for repo in watch_list if repo not in rows]
    for offset in range(0, len(watch_list), BATCH_SIZE):
        for repo, node in graph(
            watch_list[offset : offset + BATCH_SIZE], "isPrivate stargazerCount"
        ).items():
            if (stars := _count(node.get("stargazerCount"))) is not None:
                result.snapshot[repo] = stars
    for repo, stars in result.snapshot.items():
        delta, days = star_delta(day, repo, stars, history)
        result.signals[repo] = GitHubSignals(
            stars=stars, delta_7d=delta, delta_days=days
        )

    def metadata(repos):
        fields = (
            "isPrivate issues(first:1){totalCount} "
            "owner{... on User{createdAt} ... on Organization{createdAt}} "
            "defaultBranchRef{target{... on Commit{history(first:1){totalCount}}}}"
        )
        details = {}
        for repo, node in graph(repos, fields).items():
            history = ((node.get("defaultBranchRef") or {}).get("target") or {}).get(
                "history"
            ) or {}
            details[repo] = {
                "commits": _count(history.get("totalCount")),
                "issues": _count((node.get("issues") or {}).get("totalCount")),
                "owner_created_at": (node.get("owner") or {}).get("createdAt"),
            }
        return details

    _candidate_rows(result, rows, day, settings, get, metadata, set(known_repos))
    return result


def _state(path):
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (ValueError, OSError):
        return {}


def snapshot_paths(data, day):
    return (
        data / f"state/stars/{day}.json",
        data / "state/stars/discovered.json",
    )


def _published_repos(data, published, day):
    from ..models import load_briefing

    if published is None:
        return {}
    repos = {}
    for path in sorted(published.files, reverse=True):
        if not path.startswith("briefings/") or path >= f"briefings/{day}.json":
            continue
        for card in load_briefing((data / path).read_bytes()).cards:
            for source in card.sources:
                if repo := repo_key(source.url):
                    repos[repo] = None
    return repos


def collect_github(
    data, day, batch, published, settings, *, fetch, token, graphql=github_graphql
):
    from ..storage import write_json_atomic

    snapshot_path, discovered_path = snapshot_paths(data, day)
    history = {
        day - timedelta(days=offset): {
            repo: stars
            for repo, stars in _state(
                data / f"state/stars/{day - timedelta(days=offset)}.json"
            ).items()
            if _count(stars) is not None
        }
        for offset in range(1, WINDOW + 1)
    }
    recent = {
        repo: seen
        for repo, seen in _state(discovered_path).items()
        if isinstance(seen, str)
        and (day - timedelta(days=WATCH_DAYS)).isoformat() <= seen <= day.isoformat()
        and REPO.fullmatch(repo)
    }
    published_repos = _published_repos(data, published, day)
    today_repos = {
        repo
        for row in batch.findings
        for url in (
            row.finding.original_url,
            *(claim.url for claim in row.finding.claims),
        )
        if (repo := repo_key(url)) is not None
    }
    watch = (
        *sorted(today_repos),
        *sorted(recent, key=lambda repo: (recent[repo], repo), reverse=True),
        *published_repos,
    )
    result = discover_github(
        day,
        fetch,
        token,
        settings,
        history=history,
        watch=watch,
        known_repos=today_repos | published_repos.keys(),
        graphql=graphql,
    )
    snapshot = {**_state(snapshot_path), **result.snapshot}
    for repo in result.discovered:
        recent.setdefault(repo, day.isoformat())
    write_json_atomic(snapshot_path, snapshot)
    write_json_atomic(discovered_path, recent)
    return result
