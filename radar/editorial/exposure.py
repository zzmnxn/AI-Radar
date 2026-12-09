"""The exposure ledger: what each lane edition already showed readers.

Separate from Research `recent_shown`, which stops the same event revision from
becoming a card again. This ledger stops the same item from being *featured*
again in any lane for 30 days (E-02).
"""

import json
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import Field

from ..models import Contract, Count
from ..storage import write_json_atomic

EXPOSURE_PATH = "editorial/exposure.json"
WINDOW_DAYS = 30
# Editorial files that are not rebuilt by the daily baseline and must be carried.
LANE_FILES = (EXPOSURE_PATH, "editorial/weekly/", "editorial/monthly/")

Lane = Literal["daily", "weekly", "monthly"]


class ExposureEntry(Contract):
    lane: Lane
    edition: str = Field(min_length=1)
    date: date
    section: str = Field(min_length=1)
    revision: Count


class ExposureV1(Contract):
    schema_version: Literal["exposure-1.0"]
    items: dict[str, list[ExposureEntry]]


def empty():
    return ExposureV1(schema_version="exposure-1.0", items={})


def load(root: Path) -> ExposureV1:
    try:
        return ExposureV1.model_validate_json((root / EXPOSURE_PATH).read_bytes())
    except (OSError, ValueError):
        return empty()


def blocked(ledger, item_id, day, revision, *, rising_signal=False):
    """True when the item was featured in the last 30 days at this revision."""
    if rising_signal:
        return False
    oldest = day - timedelta(days=WINDOW_DAYS)
    return any(
        oldest <= entry.date <= day and entry.revision >= revision
        for entry in ledger.items.get(item_id, [])
    )


def record(ledger, *, lane, edition, day, items):
    """Return a ledger with this edition's items; reruns replace the edition."""
    oldest = day - timedelta(days=WINDOW_DAYS)
    result = {}
    for item_id, entries in ledger.items.items():
        kept = [
            entry
            for entry in entries
            if entry.date >= oldest
            and not (entry.lane == lane and entry.edition == edition)
        ]
        if kept:
            result[item_id] = kept
    for item_id, section, revision in items:
        result.setdefault(item_id, []).append(
            ExposureEntry(
                lane=lane,
                edition=edition,
                date=day,
                section=section,
                revision=revision,
            )
        )
    return ExposureV1(schema_version="exposure-1.0", items=result)


def write(stage: Path, ledger) -> str:
    write_json_atomic(stage / EXPOSURE_PATH, ledger.model_dump(mode="json"))
    return sha256((stage / EXPOSURE_PATH).read_bytes()).hexdigest()


def carry_forward(data: Path, stage: Path, files, prefixes=LANE_FILES):
    """Copy published lane files whose bytes still match the manifest."""
    copied = {}
    for path, digest in files.items():
        if not path.startswith(prefixes):
            continue
        try:
            raw = (data / path).read_bytes()
        except OSError:
            continue
        if sha256(raw).hexdigest() != digest:
            continue
        target = stage / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        copied[path] = digest
    return copied


def daily_items(feed, cards):
    """Ledger rows for Today: the shown stories and action items, not the rest list."""
    rows = []
    for story in feed.stories:
        card = cards.get(story.primary_card_id)
        if card is not None:
            rows.append((card.event_id, "today", card.revision))
    for action in feed.action_needed or []:
        card = cards.get(action.card_id)
        if card is not None:
            rows.append((card.event_id, "action_needed", card.revision))
    return rows


def parse(raw: bytes) -> ExposureV1:
    return ExposureV1.model_validate(json.loads(raw))
