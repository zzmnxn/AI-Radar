"""Build and publish the deterministic Editorial baseline from public Research."""

import re
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import yaml

from ..models import MARKUP, ResearchCard, load_briefing
from ..publish import EDITORIAL_MANIFEST, injection, transaction
from ..research_select import SECURITY
from ..slice import validate_snapshot
from ..storage import write_json_atomic
from . import exposure
from .identity import build_identity_index, load_identity_overrides
from .models import (
    ARCHIVE_PATH,
    EditorialArchiveItemV1,
    EditorialArchiveV1,
    EditorialArticleV1,
    EditorialCitedTextV1,
    EditorialFeedV1,
    EditorialManifestV1,
    EditorialStoryContentV1,
    EditorialStoryV1,
    EditorialTechV1,
    read_identity_snapshot,
    research_history_sha256,
    validate_editorial,
)

TIERS = {"must_know": 0, "worth_trying": 1, "worth_watching": 2}


def _briefings(data, research):
    briefings = []
    for path, expected in sorted(research.files.items()):
        if not re.fullmatch(r"briefings/[0-9]{4}-[0-9]{2}-[0-9]{2}\.json", path):
            if path.startswith("briefings/"):
                raise ValueError("source_mismatch file=editorial/manifest.json")
            continue
        raw = (data / path).read_bytes()
        if sha256(raw).hexdigest() != expected:
            raise ValueError("source_mismatch file=editorial/manifest.json")
        briefings.append(load_briefing(raw))
    return briefings


def _index(briefings):
    return {card.card_id: card for briefing in briefings for card in briefing.cards}


def check_editorial(data, research):
    if research is None:
        raise ValueError("source_mismatch file=editorial/manifest.json")
    return validate_editorial(data, research, _index(_briefings(data, research)))


def _label(text, limit=400, fallback="제목 없음"):
    # Preserve original wording where it fits the public plain-text contract.
    text = text.strip()[:limit]
    if re.search(MARKUP, text):
        return fallback
    return text or fallback


def _text(sentences):
    return next(
        (
            EditorialCitedTextV1(
                text=sentence.text, claim_ids=list(dict.fromkeys(sentence.claim_ids))
            )
            for sentence in sentences
            if 0 < len(sentence.text) <= 400 and not re.search(MARKUP, sentence.text)
        ),
        None,
    )


def _supported_what(card):
    supported = {claim.claim_id for claim in card.claims if claim.status == "supported"}
    return _text(
        sentence
        for sentence in card.what
        if sentence.claim_ids and set(sentence.claim_ids) <= supported
    )


def _details(stage, briefings, identity, tiers):
    coverage = defaultdict(dict)
    relations = defaultdict(list)
    for briefing in briefings:
        for card in sorted(briefing.cards, key=lambda c: c.card_id):
            key = identity.technology_by_card[card.card_id]
            coverage[key][card.card_id] = (briefing.date, card)
    for relation in identity.relations:
        relations[identity.technology_by_card[relation.source_id]].append(relation)
    items = []
    for key, entries in coverage.items():
        history = sorted(
            entries.values(),
            key=lambda entry: (
                entry[0],
                entry[1].published_at is not None,
                entry[1].published_at,
                entry[1].card_id,
            ),
        )
        first, last = history[0][0], history[-1][0]
        day, card = history[-1]
        slug = identity.detail_keys[key]
        by_source = {relation.source_id: relation.type for relation in relations[key]}
        proof = identity.evidence_by_technology[key]
        summary = next(
            (
                what
                for _, article in reversed(history)
                if isinstance(article, ResearchCard)
                and (what := _supported_what(article))
            ),
            None,
        )
        detail = EditorialTechV1(
            schema_version="editorial-tech-1.0",
            technology_id=key,
            display_name=_label(card.title_ko),
            canonical_url=proof[0] if proof else None,
            summary=summary,
            first_seen_on=first,
            last_seen_on=last,
            articles=[
                EditorialArticleV1(
                    card_id=article.card_id,
                    date=article_day,
                    relation=by_source.get(article.card_id, "first_coverage"),
                )
                for article_day, article in history
            ],
            related=relations[key],
            sources=list(
                dict.fromkeys(
                    source.url for _, article in history for source in article.sources
                )
            ),
        )
        write_json_atomic(
            stage / f"editorial/tech/{slug}.json", detail.model_dump(mode="json")
        )
        items.append(
            EditorialArchiveItemV1(
                item_id=f"coverage-{slug}",
                type="technology_coverage",
                technology_id=key,
                representative_card_id=card.card_id,
                headline=_label(card.title_ko),
                category=_label(card.category, fallback="기타"),
                briefing_date=day,
                coverage_count=len(history),
                summary=summary.text if summary else None,
                coverage_relation=by_source.get(card.card_id, "first_coverage"),
                detail_key=slug,
                tier=tiers.get(card.card_id, card.tier)
                if isinstance(card, ResearchCard)
                else None,
            )
        )
    archive = EditorialArchiveV1(
        schema_version="editorial-archive-1.0",
        items=sorted(
            items, key=lambda item: (-item.briefing_date.toordinal(), item.item_id)
        ),
        aliases=identity.aliases,
    )
    write_json_atomic(stage / ARCHIVE_PATH, archive.model_dump(mode="json"))


def lane_filter_enabled(config):
    try:
        raw = (config / "pipeline.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    document = yaml.safe_load(raw) or {}
    return (document.get("lanes") or {}).get("enabled") is True


def bare_repo(url):
    parts = urlsplit(str(url))
    return parts.hostname == "github.com" and len(parts.path.strip("/").split("/")) == 2


def _today_cards(briefing, filter_lanes):
    """Security news about products the reader does not use stays in the card list."""
    return [
        card
        for card in briefing.cards
        if isinstance(card, ResearchCard)
        and (not filter_lanes or card.lane == "daily")
        and (card.category != SECURITY or card.interest_fit == 3)
    ]


def _stories(cards, identity):
    stories, seen = [], set()
    for card in sorted(
        cards, key=lambda card: (TIERS[card.tier], -card.score, card.card_id)
    ):
        if card.event_id in seen or (what := _text(card.what)) is None:
            continue
        seen.add(card.event_id)
        stories.append(
            EditorialStoryV1(
                story_id=f"baseline-{card.card_id}",
                technology_id=identity.technology_by_card[card.card_id],
                primary_card_id=card.card_id,
                source_card_ids=[card.card_id],
                headline=_label(card.title_ko, 60),
                hook="Research 브리핑에서 선정",
                what=what,
                why=_text(card.why),
                content=EditorialStoryContentV1(type="story", paragraphs=[what]),
                related_card_ids=[],
                why_source="rule",
            )
        )
        if len(stories) == 5:
            break
    return stories


def _carry_prior_feeds(data, stage, research, day):
    """Keep past editions only while their Research source bytes still match."""
    try:
        manifest = EditorialManifestV1.model_validate_json(
            (data / EDITORIAL_MANIFEST).read_bytes()
        )
    except (ValueError, OSError):
        return {}

    tiers = {}
    for key, digest in manifest.files.items():
        if not key.startswith("editorial/feeds/"):
            continue
        try:
            raw = (data / key).read_bytes()
            if sha256(raw).hexdigest() != digest:
                continue
            feed = EditorialFeedV1.model_validate_json(raw)
        except (ValueError, OSError):
            continue
        if (
            feed.date >= day
            or key != f"editorial/feeds/{feed.date}.json"
            or research.files.get(f"briefings/{feed.date}.json") != feed.source_sha256
        ):
            continue
        target = stage / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        tiers.update(feed.tiers or {})
    return tiers


def _carry_lane_files(data, stage, feed, cards):
    """Keep weekly, monthly and exposure files and record today's shown items."""
    try:
        previous = EditorialManifestV1.model_validate_json(
            (data / EDITORIAL_MANIFEST).read_bytes()
        )
    except (ValueError, OSError):
        files = {}
    else:
        files = previous.files
    exposure.carry_forward(data, stage, files)
    ledger = exposure.record(
        exposure.load(stage),
        lane="daily",
        edition=feed.date.isoformat(),
        day=feed.date,
        items=exposure.daily_items(feed, cards),
    )
    exposure.write(stage, ledger)


def publish_editorial(data, day, research_run_id, *, preview, config):
    with transaction(data, editorial=True) as stage:
        research = validate_snapshot(data).published
        if not research or research.date != day or research.run_id != research_run_id:
            return "skipped"
        briefings = _briefings(data, research)
        cards = _index(briefings)
        prior_cards, prior_aliases = {}, {}
        if (data / EDITORIAL_MANIFEST).is_file():
            try:
                previous = validate_editorial(data, research, cards)
            except (ValueError, OSError):
                pass
            else:
                if previous.source_history_sha256 is not None:
                    return "skipped"
            try:
                prior_cards, prior_aliases = read_identity_snapshot(data)
            except (ValueError, OSError):
                pass

        injection("editorial")
        identity = build_identity_index(
            briefings,
            overrides=load_identity_overrides(config / "merge_overrides.yaml"),
            prior_cards=prior_cards,
            prior_aliases=prior_aliases,
            **({"max_lookups": 0} if preview else {}),
        )
        _details(
            stage, briefings, identity, _carry_prior_feeds(data, stage, research, day)
        )
        today = _today_cards(briefings[-1], lane_filter_enabled(config))
        now = datetime.now(timezone.utc)
        source = f"briefings/{day}.json"
        source_fields = dict(
            source_run_id=research.run_id,
            source_sha256=research.files[source],
            editorial_run_id=uuid4().hex,
        )
        feed = EditorialFeedV1(
            schema_version="editorial-1.0",
            date=day,
            generated_at=now,
            stories=_stories(today, identity),
            dropped_count=0,
            fallback=True,
            tiers={card.card_id: card.tier for card in today},
            **source_fields,
        )
        write_json_atomic(
            stage / f"editorial/feeds/{day}.json", feed.model_dump(mode="json")
        )
        _carry_lane_files(data, stage, feed, {card.card_id: card for card in today})
        manifest = EditorialManifestV1(
            schema_version="editorial-manifest-1.0",
            published_date=day,
            source_history_sha256=research_history_sha256(research),
            published_at=now,
            **source_fields,
            files={
                file.relative_to(stage).as_posix(): sha256(
                    file.read_bytes()
                ).hexdigest()
                for file in sorted((stage / Path("editorial")).rglob("*.json"))
            },
        )
        write_json_atomic(stage / EDITORIAL_MANIFEST, manifest.model_dump(mode="json"))
        validate_editorial(stage, research, cards, source_root=data)
    return "ok"
