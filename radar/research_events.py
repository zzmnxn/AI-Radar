"""Group research findings into events: URL rules first, then one model call."""

from hashlib import sha256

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


def url_key(url):
    """The merge key of a specific document, or None for a repository-wide page.

    A CHANGELOG file or release list carries many unrelated changes.
    """
    url = canonical_url(url)
    key = external_key(url)
    if key:
        return None if key[0] == "github_repo" else str(key)
    parts = url.split("?")[0].rstrip("/")
    if "github.com/" in parts or "githubusercontent.com/" in parts:
        if parts.endswith("/releases") or parts.lower().endswith("changelog.md"):
            return None
    return url


def _rule_groups(findings):
    groups = {}
    for index, item in enumerate(findings):
        key = url_key(item.finding.original_url)
        groups.setdefault(key or f"#{index}", []).append(index)
    return list(groups.values())


def _listing(findings, rule_groups):
    group_of = {i: n for n, group in enumerate(rule_groups, 1) for i in group}
    return [
        {
            "number": index + 1,
            "title": item.finding.title[:120],
            "what": item.finding.what.split(". ")[0][:200],
            "url": str(item.finding.original_url),
            "url_group": group_of[index],
        }
        for index, item in enumerate(findings)
    ]


def _event_id(members):
    # The representative URL is the smallest, so row order does not change the id.
    url = min(canonical_url(m.finding.original_url) for m in members)
    topics = sorted(m.finding.topic_key or m.entry_key for m in members)
    return "res_" + sha256("|".join([url, *topics]).encode()).hexdigest()[:16]


def group_events(findings: list[BatchFinding], cluster, *, recent=()):
    """Return (events, fallback). `cluster(listing, recent)` returns None on failure."""
    rule_groups = _rule_groups(findings)
    answer = cluster(_listing(findings, rule_groups), list(recent)) if findings else []
    fallback = answer is None
    known = {row["event_id"]: row["revision"] for row in recent}
    grouped, used, matched = [], set(), set()
    if fallback:
        grouped = [(group, None, False) for group in rule_groups]
        used = set(range(len(findings)))
    else:
        for entry in answer:
            indexes = [
                n - 1
                for n in dict.fromkeys(entry.finding_numbers)
                if 1 <= n <= len(findings) and n - 1 not in used
            ]
            if not indexes:
                continue
            prior = entry.matches_event_id
            if prior not in known or prior in matched:
                prior = None
            matched.add(prior)
            used.update(indexes)
            grouped.append((indexes, prior, entry.has_new_information))
    grouped += [([i], None, False) for i in range(len(findings)) if i not in used]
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
