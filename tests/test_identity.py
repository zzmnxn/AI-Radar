import json
from pathlib import Path

import pytest

from radar.editorial.identity import build_identity_index, load_identity_overrides
from radar.http import FetchError, Response
from radar.models import load_briefing
from test_editorial_fixtures import FIXTURE

SITE = "https://sessiongraph.ai/"
REPO = "https://github.com/arvindell/sessiongraph"
REPO_API = "https://api.github.com/repos/arvindell/sessiongraph"
OLD = "card_cead9c97fad0ee4e"
NEW = "card_43bd9511fcdd378a"
CROSSLINK = Path(__file__).parent / "fixtures/crosslink"


@pytest.fixture
def briefings():
    return [
        load_briefing(path.read_bytes())
        for path in sorted((FIXTURE / "briefings").glob("*.json"))
    ]


@pytest.fixture
def fetch():
    pages = {SITE: "sessiongraph-site.html", REPO_API: "sessiongraph-repo.json"}

    def recorded(url, **kwargs):
        if url not in pages:
            raise FetchError("fixture_missing")
        return Response(url, 200, {}, (CROSSLINK / pages[url]).read_bytes())

    return recorded


def test_sessiongraph_linked_by_crosslink(briefings, fetch):
    index = build_identity_index(briefings, fetch=fetch)
    assert (
        index.technology_by_card[OLD]
        == index.technology_by_card[NEW]
        == "gh:arvindell/sessiongraph"
    )
    relation = next(
        r for r in index.relations if (r.source_id, r.target_id) == (NEW, OLD)
    )
    assert relation.type == "rediscovery"
    assert {str(url) for url in relation.evidence_urls} == {SITE, REPO}


def test_same_name_not_merged(briefings, fetch):
    current = briefings[-1]
    original = next(c for c in current.cards if c.card_id == NEW)
    namesake = original.model_copy(
        update={
            "card_id": "card_namesake",
            "sources": [
                original.sources[0].model_copy(
                    update={"url": "https://github.com/other/sessiongraph"}
                )
            ],
        }
    )
    modified = current.model_copy(update={"cards": [*current.cards, namesake]})
    index = build_identity_index([modified], fetch=fetch)
    assert index.technology_by_card[NEW] == "gh:arvindell/sessiongraph"
    assert index.technology_by_card["card_namesake"] == "unresolved:card_namesake"


def test_deskchap_versions_are_update(briefings, fetch):
    old, new = "card_0e842e980dc531bf", "card_a2ce7ac24bd43892"
    overrides = load_identity_overrides(Path("config/merge_overrides.yaml"))
    index = build_identity_index(briefings, fetch=fetch, overrides=overrides)
    assert (
        index.technology_by_card[old]
        == index.technology_by_card[new]
        == "gh:lukamaga/deskchap"
    )
    relation = next(
        r for r in index.relations if (r.source_id, r.target_id) == (new, old)
    )
    assert relation.type == "update"
    assert "https://github.com/lukamaga/deskchap/releases/tag/v1.1.0" in {
        str(url) for url in relation.evidence_urls
    }


def test_alias_map_resolves_old_unresolved_id(briefings, fetch):
    before = build_identity_index(
        briefings, fetch=lambda url, **kwargs: Response(url, 404, {}, None)
    )
    after = build_identity_index(reversed(briefings), fetch=fetch)
    saved_id = before.technology_by_card[OLD]
    canonical = after.technology_by_card[NEW]
    assert after.aliases[saved_id] == canonical
    assert after.aliases["site:sessiongraph.ai"] == canonical
    assert after.detail_keys[after.aliases[saved_id]] == after.detail_keys[canonical]


def test_one_way_link_is_not_identity(briefings, fetch):
    def without_backlink(url, **kwargs):
        if url == REPO_API:
            return Response(
                url, 200, {}, b'{"full_name":"arvindell/sessiongraph","homepage":null}'
            )
        return fetch(url, **kwargs)

    index = build_identity_index(briefings, fetch=without_backlink)
    assert index.technology_by_card[OLD] == f"unresolved:{OLD}"
    assert index.technology_by_card[NEW] == f"unresolved:{NEW}"


def test_same_release_is_rediscovery(briefings):
    current = briefings[-1]
    original = next(c for c in current.cards if c.card_id == "card_a2ce7ac24bd43892")
    repeated = original.model_copy(update={"card_id": "card_repeat"})
    modified = current.model_copy(update={"cards": [original, repeated]})
    index = build_identity_index(
        [modified],
        overrides=load_identity_overrides(Path("config/merge_overrides.yaml")),
        max_lookups=0,
    )
    assert [relation.type for relation in index.relations] == ["rediscovery"]


def test_zero_lookup_budget_uses_only_manual_evidence(briefings):
    def unexpected(url, **kwargs):
        pytest.fail(f"unexpected lookup {url}")

    index = build_identity_index(
        briefings,
        overrides=load_identity_overrides(Path("config/merge_overrides.yaml")),
        fetch=unexpected,
        max_lookups=0,
    )
    assert index.technology_by_card["card_a2ce7ac24bd43892"] == "gh:lukamaga/deskchap"
    assert index.technology_by_card[OLD] == f"unresolved:{OLD}"


def test_verified_identity_survives_unavailable_crosslinks(tmp_path, briefings, fetch):
    from hashlib import sha256

    from radar.editorial.build import _details
    from radar.editorial.models import read_identity_snapshot
    from radar.storage import write_json_atomic

    before = build_identity_index(briefings, fetch=fetch)
    _details(tmp_path, briefings, before, {})
    manifest = json.loads((FIXTURE / "editorial/manifest.json").read_bytes())
    manifest["files"].update(
        {
            path.relative_to(tmp_path).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in (tmp_path / "editorial").rglob("*.json")
        }
    )
    write_json_atomic(tmp_path / "editorial/manifest.json", manifest)
    prior_cards, prior_aliases = read_identity_snapshot(tmp_path)
    after = build_identity_index(
        briefings, max_lookups=0, prior_cards=prior_cards, prior_aliases=prior_aliases
    )
    assert after.technology_by_card[OLD] == before.technology_by_card[OLD]
    assert after.technology_by_card[NEW] == before.technology_by_card[NEW]
    assert after.aliases["site:sessiongraph.ai"] == before.technology_by_card[OLD]


def test_community_claim_is_not_used_as_public_summary(tmp_path, briefings):
    from radar.editorial.build import _details
    from radar.models import ResearchCard

    current = briefings[-1]
    card = next(card for card in current.cards if isinstance(card, ResearchCard))
    community = card.model_copy(
        update={
            "claims": [
                claim.model_copy(update={"status": "community_unverified"})
                for claim in card.claims
            ]
        }
    )
    day = current.model_copy(update={"cards": [community]})
    _details(tmp_path, [day], build_identity_index([day], max_lookups=0), {})
    archive = json.loads((tmp_path / "editorial/archive.json").read_bytes())
    assert archive["items"][0]["summary"] is None
