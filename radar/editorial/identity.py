"""Group public cards by corroborated project identity without changing their IDs."""

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import yaml
from pydantic import Field, HttpUrl, TypeAdapter

from ..http import ARTICLE_BYTES, FetchError, safe_get
from ..models import Briefing, BriefingV2, Contract, ResearchCard
from ..normalize import canonical_url, external_key, release_key
from .models import EditorialRelationV1, TechnologyId

MAX_LOOKUPS = 60
REPO_NAME = re.compile(r"[a-z0-9_.-]+/[a-z0-9_.-]+")
NO_TIMESTAMP = datetime.min.replace(tzinfo=timezone.utc)


class IdentityOverride(Contract):
    technology_id: TechnologyId
    evidence_urls: list[HttpUrl] = Field(min_length=1)


@dataclass(frozen=True)
class IdentityIndex:
    technology_by_card: dict[str, str]
    detail_keys: dict[str, str]
    aliases: dict[str, str]
    evidence_by_technology: dict[str, list[str]]
    relations: list[EditorialRelationV1]


def load_identity_overrides(path: Path) -> dict[str, IdentityOverride]:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    overrides = TypeAdapter(dict[str, IdentityOverride]).validate_python(
        config.get("editorial_identity", {})
    )
    return {canonical_url(url): override for url, override in overrides.items()}


def _repo(url):
    if _origin(url) is None:
        return None
    key = external_key(url)
    if key is None:
        return None
    kind, value = key
    if kind == "github_release":
        value = value[0]
    if kind in {"github_repo", "github_release"} and REPO_NAME.fullmatch(value):
        return value
    return None


def _repo_url(repo):
    return f"https://github.com/{repo}"


def _origin(url):
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (
            parts.scheme in {"https", "http"}
            and host
            and re.fullmatch(r"[a-z0-9.-]+", host)
            and parts.username is None
            and parts.port is None
        ):
            return f"{parts.scheme}://{host}/"
    except ValueError:
        pass
    return None


class _RepoLinks(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.repos = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a" and (href := dict(attrs).get("href")):
            try:
                repo = _repo(urljoin(self.base, href))
            except ValueError:
                return
            if repo:
                self.repos.add(repo)


def _crosslinks(urls, fetch, max_lookups):
    remaining = max_lookups

    @cache
    def lookup(url):
        nonlocal remaining
        if remaining <= 0:
            return None
        remaining -= 1
        try:
            response = fetch(url, max_bytes=ARTICLE_BYTES)
        except FetchError:
            return None
        return response if response.status == 200 else None

    @cache
    def link_repos(site):
        response = lookup(site)
        if response is None or not response.body or _origin(response.final_url) != site:
            return set()
        parser = _RepoLinks(response.final_url)
        parser.feed(response.body.decode("utf-8", errors="replace"))
        return parser.repos

    @cache
    def repo_site(repo):
        url = f"https://api.github.com/repos/{repo}"
        response = lookup(url)
        if response is None or response.final_url != url or not response.body:
            return None
        try:
            metadata = json.loads(response.body)
        except (ValueError, UnicodeError):
            return None
        if (
            not isinstance(metadata, dict)
            or str(metadata.get("full_name", "")).lower() != repo
            or metadata.get("fork") is not False
        ):
            return None
        homepage = metadata.get("homepage")
        if isinstance(homepage, str):
            return _origin(homepage)

    proved = defaultdict(set)
    for url in urls:
        site = _origin(url)
        if repo := _repo(url):
            if (homepage := repo_site(repo)) and repo in link_repos(homepage):
                proved[homepage].add(repo)
        elif (
            site
            and canonical_url(url) == site
            and urlsplit(site).hostname != "github.com"
        ):
            for repo in sorted(link_repos(site)):
                if repo_site(repo) == site:
                    proved[site].add(repo)
    return proved


def _identity(urls, overrides, crosslinks):
    proofs = defaultdict(set)
    manual = defaultdict(set)
    for url in urls:
        repo = _repo(url)
        override = overrides.get(url) or (
            overrides.get(canonical_url(_repo_url(repo))) if repo else None
        )
        if override:
            manual[override.technology_id].update(
                str(e) for e in override.evidence_urls
            )
        for site, repos in crosslinks.items():
            matches = {repo} & repos if repo else (repos if url == site else set())
            for match in matches:
                proofs[f"gh:{match}"].update([site, _repo_url(match)])
    manual_repos = {key for key in manual if key.startswith("gh:")}
    if manual_repos:
        candidates = manual_repos
    else:
        candidates = set(proofs) or set(manual)
    if len(candidates) == 1:
        key = next(iter(candidates))
        return key, proofs[key] | manual[key], True
    return None, set(), bool(candidates)


def _supported_releases(card, technology_id):
    if not isinstance(card, ResearchCard) or not technology_id.startswith("gh:"):
        return {}
    facts = {claim_id for sentence in card.what for claim_id in sentence.claim_ids}
    return {
        release[1]: str(claim.url)
        for claim in card.claims
        if claim.status == "supported"
        and claim.claim_id in facts
        and (release := release_key(str(claim.url)))
        and release[0] == technology_id[3:]
    }


def _relation(new, old, technology_id, evidence):
    older = _supported_releases(old, technology_id)
    newer = _supported_releases(new, technology_id)
    update = bool(
        older
        and newer
        and older.keys().isdisjoint(newer)
        and old.published_at
        and new.published_at
        and old.published_at < new.published_at
    )
    if update:
        evidence = evidence | set(older.values()) | set(newer.values())
    fingerprint = sha256(f"{new.card_id}:{old.card_id}".encode()).hexdigest()[:16]
    return EditorialRelationV1(
        relation_id=f"identity-{fingerprint}",
        type="update" if update else "rediscovery",
        source_id=new.card_id,
        target_id=old.card_id,
        status="verified",
        evidence_urls=sorted(evidence),
        decision_version="identity-v1",
    )


def _detail_key(technology_id):
    slug = re.sub(r"[^a-z0-9]+", "-", technology_id.lower()).strip("-")[:64].rstrip("-")
    digest = sha256(technology_id.encode()).hexdigest()[:16]
    return f"{slug}-{digest}"


def build_identity_index(
    briefings: Iterable[Briefing | BriefingV2],
    *,
    overrides: Mapping[str, IdentityOverride] | None = None,
    prior_cards: Mapping[str, tuple[str, list[str]]] | None = None,
    prior_aliases: Mapping[str, str] | None = None,
    fetch=safe_get,
    max_lookups: int = MAX_LOOKUPS,
) -> IdentityIndex:
    """Build article membership, relationship evidence and old-ID redirects."""
    overrides = overrides or {}
    prior_cards = prior_cards or {}
    rows = sorted(
        ((briefing.date, card) for briefing in briefings for card in briefing.cards),
        key=lambda row: (row[0], row[1].published_at or NO_TIMESTAMP, row[1].card_id),
    )
    urls = {
        card.card_id: sorted({canonical_url(source.url) for source in card.sources})
        for _, card in rows
    }
    crosslinks = _crosslinks(
        dict.fromkeys(url for _, card in reversed(rows) for url in urls[card.card_id]),
        fetch,
        max_lookups,
    )
    identities, aliases, relations = {}, {}, []
    evidence = defaultdict(set)
    previous = {}
    for _, card in rows:
        unresolved = f"unresolved:{card.card_id}"
        technology, proof, has_candidates = _identity(
            urls[card.card_id], overrides, crosslinks
        )
        if not has_candidates and card.card_id in prior_cards:
            technology, proof = prior_cards[card.card_id]
        technology = technology or unresolved
        identities[card.card_id] = technology
        evidence[technology].update(proof)
        if technology != unresolved:
            aliases[unresolved] = technology
        prior = previous.get(technology)
        if prior is not None and prior.card_id != card.card_id:
            relations.append(_relation(card, prior, technology, evidence[technology]))
        previous[technology] = card

    active = set(identities.values())
    for site, repos in crosslinks.items():
        old = f"site:{urlsplit(site).hostname}"
        if len(repos) == 1 and old not in active:
            new = f"gh:{next(iter(repos))}"
            if new in active:
                aliases[old] = new
    moved = defaultdict(set)
    for card, (old, _) in prior_cards.items():
        if card in identities:
            moved[old].add(identities[card])
    for old, targets in moved.items():
        if old not in active and len(targets) == 1:
            target = next(iter(targets))
            if not target.startswith("unresolved:"):
                aliases[old] = target
    for old, previous_target in (prior_aliases or {}).items():
        target = aliases.get(previous_target, previous_target)
        if old not in active and target in active:
            aliases.setdefault(old, target)
    return IdentityIndex(
        technology_by_card=identities,
        detail_keys={key: _detail_key(key) for key in sorted(active)},
        aliases=dict(sorted(aliases.items())),
        evidence_by_technology={key: sorted(evidence[key]) for key in sorted(active)},
        relations=relations,
    )
