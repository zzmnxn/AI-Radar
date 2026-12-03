"""Replay recorded Curator and Editor responses against a published Research snapshot."""

import json
from datetime import date
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from ..models import Contract, ResearchCard
from ..publish import injection
from ..slice import validate_snapshot
from ..storage import write_json_atomic
from .build import _briefings
from .models import (
    MANIFEST_PATH,
    EditorialFeedV1,
    EditorialIds,
    EditorialStoryV1,
    EditorialTechV1,
    research_history_sha256,
    validate_editorial,
)

MAX_STORIES = 5
REPLAY_VERSION = "recorded-shadow-1"


class CuratorSelection(Contract):
    ranked_card_ids: EditorialIds


class RecordedResponses(Contract):
    curator: CuratorSelection
    editor: dict[str, object]


def _supported(card):
    return {claim.claim_id for claim in card.claims if claim.status == "supported"}


def _story_error(story, card, cards, technology):
    if story.primary_card_id != card.card_id or story.technology_id != technology:
        return "candidate_mismatch"
    if set(story.source_card_ids + story.related_card_ids) - cards.keys():
        return "unknown_card_id"
    supported = set().union(*(_supported(cards[key]) for key in story.source_card_ids))
    if story.claim_ids() - supported:
        return "unsupported_claim"
    if story.content.type == "comparison":
        previous = cards.get(card.update_of)
        if (
            previous is None
            or previous.card_id == card.card_id
            or set(story.source_card_ids)
            != {
                previous.card_id,
                card.card_id,
            }
        ):
            return "missing_update_pair"
        if any(
            set(row.left.claim_ids) - _supported(previous)
            or set(row.right.claim_ids) - _supported(card)
            for row in story.content.rows
        ):
            return "comparison_claim_side"
    return None


def run_recorded_shadow(
    data: Path, recorded: Path, output: Path, day: date | None = None
):
    """Return the isolated output path and whether the existing result was reused."""
    if output.resolve().is_relative_to(data.resolve()):
        raise ValueError("shadow output must be outside public data")
    research = validate_snapshot(data).published
    if research is None:
        raise ValueError("shadow requires a published Research snapshot")
    day = day or research.date
    briefings = _briefings(data, research)
    latest = next((briefing for briefing in briefings if briefing.date == day), None)
    if latest is None:
        raise ValueError("shadow date has no published Research briefing")
    public_cards = {
        card.card_id: card for briefing in briefings for card in briefing.cards
    }
    published = validate_editorial(data, research, public_cards)
    raw = recorded.read_bytes()
    fingerprint = sha256(
        f"{REPLAY_VERSION}:{day}:{research_history_sha256(research)}:"
        f"{sha256((data / MANIFEST_PATH).read_bytes()).hexdigest()}:{sha256(raw).hexdigest()}".encode()
    ).hexdigest()
    path = output / f"{day}.json"
    try:
        cached = json.loads(path.read_bytes())
        if cached["fingerprint"] == fingerprint:
            EditorialFeedV1.model_validate(cached["feed"])
            return path, True
    except (OSError, ValueError, KeyError, TypeError):
        pass

    injection("editorial")
    responses = RecordedResponses.model_validate_json(raw)
    cards = {
        card.card_id: card
        for briefing in briefings
        if briefing.date <= day
        for card in briefing.cards
        if isinstance(card, ResearchCard)
    }
    today = {card.card_id for card in latest.cards if isinstance(card, ResearchCard)}
    ranked = responses.curator.ranked_card_ids
    if set(ranked) - today:
        raise ValueError("Curator selected a card outside the target briefing")
    technologies = {}
    for name in published.files:
        if name.startswith("editorial/tech/"):
            detail = EditorialTechV1.model_validate_json((data / name).read_bytes())
            technologies.update(
                (article.card_id, detail.technology_id) for article in detail.articles
            )

    stories, dropped = [], []
    seen_events, seen_stories = set(), set()

    def edit(candidate_ids):
        for key in candidate_ids:
            try:
                story = EditorialStoryV1.model_validate(responses.editor[key])
            except (KeyError, ValidationError):
                dropped.append({"card_id": key, "code": "missing_or_invalid_story"})
                continue
            error = _story_error(story, cards[key], cards, technologies.get(key))
            if not error and (
                story.story_id in seen_stories or cards[key].event_id in seen_events
            ):
                error = "duplicate_story"
            if error:
                dropped.append(
                    {"card_id": key, "story_id": story.story_id, "code": error}
                )
                continue
            stories.append(story)
            seen_events.add(cards[key].event_id)
            seen_stories.add(story.story_id)

    edit(ranked[:MAX_STORIES])
    edit(ranked[MAX_STORIES : MAX_STORIES + len(dropped)])
    feed = EditorialFeedV1(
        schema_version="editorial-1.0",
        date=day,
        source_run_id=latest.run_id,
        source_sha256=research.files[f"briefings/{day}.json"],
        editorial_run_id=fingerprint,
        generated_at=latest.generated_at,
        stories=stories,
        dropped_count=len(dropped),
    )
    write_json_atomic(
        path,
        {
            "fingerprint": fingerprint,
            "mode": "recorded",
            "model_calls": 0,
            "dropped": dropped,
            "feed": feed.model_dump(mode="json"),
        },
    )
    return path, False
