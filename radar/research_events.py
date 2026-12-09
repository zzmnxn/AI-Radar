"""Premerge research findings by identity before asking the model to match events."""

from hashlib import sha256
from urllib.parse import urlsplit

from pydantic import Field

from .models import Contract, Count
from .normalize import canonical_url, external_key
from .research import BatchFinding


class Cluster(Contract):
    finding_numbers: list[int] = Field(min_length=1, max_length=100)
    matches_event_id: str | None
    # Only meaningful with a match: a re-discovery alone is not an update.
    has_new_information: bool


class Clusters(Contract):
    groups: list[Cluster] = Field(max_length=100)


class ResearchEvent(Contract):
    event_id: str
    revision: Count
    members: list[BatchFinding] = Field(min_length=1)

    @property
    def agents(self):
        return sorted({m.agent for m in self.members})


PRODUCT_KEYS = {"github_release", "arxiv"}


def url_key(url):
    """A release, normalized document, or repository identity.

    A CHANGELOG file or release list carries many unrelated changes.
    """
    url = canonical_url(url)
    key = external_key(url)
    if key:
        return key
    parts = url.split("?")[0].rstrip("/")
    if "github.com/" in parts or "githubusercontent.com/" in parts:
        if parts.endswith("/releases") or parts.lower().endswith("changelog.md"):
            return None
    return "url", url


def _repo_scope(url):
    parts = urlsplit(str(url))
    segments = parts.path.strip("/").split("/")
    if (
        parts.hostname in {"github.com", "raw.githubusercontent.com"}
        and len(segments) >= 2
    ):
        return "/".join(segments[:2]).lower()
    return None


def _rule_groups(keys):
    groups = {}
    for index, key in enumerate(keys):
        groups.setdefault(key or f"#{index}", []).append(index)
    return list(groups.values())


def _listing(findings, rule_groups):
    return [
        {
            "number": group[0] + 1,
            "url": str(findings[group[0]].finding.original_url),
            "findings": [
                {"title": item.title[:120], "what": item.what.split(". ")[0][:200]}
                for item in (findings[index].finding for index in group)
            ],
        }
        for group in rule_groups
    ]


def _event_id(members):
    # The representative URL is the smallest, so row order does not change the id.
    url = min(canonical_url(m.finding.original_url) for m in members)
    topics = sorted(m.finding.topic_key or m.entry_key for m in members)
    return "res_" + sha256("|".join([url, *topics]).encode()).hexdigest()[:16]


def group_events(findings: list[BatchFinding], cluster, *, recent=()):
    """Return (events, fallback). `cluster(listing, recent)` returns None on failure."""
    urls = [item.finding.original_url for item in findings]
    keys = [url_key(url) for url in urls]
    rule_groups = _rule_groups(keys)
    by_number = {group[0] + 1: group for group in rule_groups}
    answer = cluster(_listing(findings, rule_groups), list(recent)) if findings else []
    fallback = answer is None
    known = {row["event_id"]: row["revision"] for row in recent}
    grouped, used, matched = [], set(), set()
    if fallback:
        grouped = [(group, None, False) for group in rule_groups]
        used = set(range(len(findings)))
    else:
        for entry in answer:
            groups = [
                by_number[n]
                for n in dict.fromkeys(entry.finding_numbers)
                if n in by_number and by_number[n][0] not in used
            ]
            if not groups:
                continue
            indexes = [index for group in groups for index in group]
            # Only product identities block a model group: another release, paper or
            # repository. Different documents about one change may still merge.
            identities = {
                keys[index]
                for index in indexes
                if keys[index] is not None and keys[index][0] in PRODUCT_KEYS
            }
            repos = {repo for index in indexes if (repo := _repo_scope(urls[index]))}
            used.update(indexes)
            if len(identities) > 1 or len(repos) > 1:
                grouped.extend((group, None, False) for group in groups)
                continue
            prior = entry.matches_event_id
            if prior not in known or prior in matched:
                prior = None
            matched.add(prior)
            grouped.append((indexes, prior, entry.has_new_information))
    grouped += [(group, None, False) for group in rule_groups if group[0] not in used]
    events = []
    for indexes, prior, updated in grouped:
        members = [findings[i] for i in indexes]
        events.append(
            ResearchEvent(
                event_id=prior or _event_id(members),
                revision=known[prior] + updated if prior else 1,
                members=members,
            )
        )
    return events, fallback
