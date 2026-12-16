"""This week's edition: rising tools, widely discussed posts and a change digest.

It runs inside the daily run as its own Editorial transaction. Every day from
Monday it publishes last ISO week's edition unless that file already exists,
so a missed Monday is retried until Sunday (J-02, E-01).
"""

import json
import sys
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from shutil import copyfile

from pydantic import Field

from ..discover.github import repo_key, star_delta
from ..models import Contract, ResearchCard
from ..publish import EDITORIAL_MANIFEST, transaction
from ..slice import validate_snapshot
from ..storage import write_json_atomic
from . import exposure
from .build import _briefings, lane_filter_enabled
from .models import (
    EditionWeeklyV1,
    EditorialId,
    EditorialManifestV1,
    ShortEditorialText,
    WeeklyDigestV1,
    WeeklyPickV1,
    validate_editorial,
)

RISING_CANDIDATES = 40
DISCUSSED_CANDIDATES = 20
MIN_RISING_STARS = 100
MIN_DISCUSSED_HN = 100
REAPPEAR_STARS = 1000
REAPPEAR_HN = 200
PROMPT = Path(__file__).resolve().parents[2] / "prompts/editorial/chief-weekly.md"


class ChiefRising(Contract):
    card_id: EditorialId
    reason: ShortEditorialText
    try_command: ShortEditorialText | None = None


class ChiefDiscussed(Contract):
    card_id: EditorialId
    reason: ShortEditorialText


class ChiefDigest(Contract):
    product: ShortEditorialText
    summary: ShortEditorialText


class ChiefWeekly(Contract):
    rising: list[ChiefRising] = Field(max_length=5)
    discussed: list[ChiefDiscussed] = Field(max_length=5)
    digest: list[ChiefDigest] = Field(max_length=30)


def covered_week(day: date):
    """The ISO week this run publishes: always the previous one."""
    start = day - timedelta(days=day.weekday() + 7)
    year, week, _ = start.isocalendar()
    return f"{year}-W{week:02d}", start, start + timedelta(days=6)


def weekly_path(week):
    return f"editorial/weekly/{week}.json"


def _stars(data, day):
    """Star counts measured on `day` and the seven days before it."""
    snapshots = {}
    for offset in range(8):
        when = day - timedelta(days=offset)
        try:
            value = json.loads((data / f"state/stars/{when}.json").read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(value, dict):
            snapshots[when] = value
    return snapshots


def _signal(card, snapshots, day):
    """Recompute stars from the latest snapshot rather than the card's first day.

    Returns (stars, delta, days covered by the delta, daily star counts).
    """
    repo = next((key for source in card.sources if (key := repo_key(source.url))), None)
    if repo is None:
        return None, None, None, []
    for offset in range(8):
        latest = day - timedelta(days=offset)
        stars = snapshots.get(latest, {}).get(repo)
        if isinstance(stars, int):
            delta, days = star_delta(latest, repo, stars, snapshots)
            history = [
                count
                for back in range(7, -1, -1)
                if isinstance(
                    count := snapshots.get(latest - timedelta(days=back), {}).get(repo),
                    int,
                )
            ]
            return stars, delta, days, history
    return None, None, None, []


def _product(card):
    repo = next((key for source in card.sources if (key := repo_key(source.url))), None)
    return repo or card.title_ko[:60]


def collect(data, research, day, *, lookup=None, ledger=None):
    """Return (week, start, end, rising, discussed, digest) candidate rows."""
    week, start, end = covered_week(day)
    snapshots = _stars(data, day)
    ledger = ledger or exposure.empty()
    rising, discussed, digest = [], [], {}
    seen = set()
    for briefing in _briefings(data, research):
        if not start <= briefing.date <= end:
            continue
        for card in briefing.cards:
            if (
                not isinstance(card, ResearchCard)
                or card.lane != "weekly"
                or card.event_id in seen
            ):
                continue
            seen.add(card.event_id)
            if card.digest_only:
                group = digest.setdefault(
                    _product(card), {"card_ids": [], "changes": [], "urls": []}
                )
                group["card_ids"].append(card.card_id)
                group["urls"] += [source.url for source in card.sources[:1]]
                group["changes"] += [change.text[:200] for change in card.changes]
                continue
            stars, delta, days, history = _signal(card, snapshots, day)
            hn = None
            if lookup is not None and card.sources:
                hn = lookup.reaction(card.sources[0].url).get("hn_points")
            loud = (delta or 0) >= REAPPEAR_STARS or (hn or 0) >= REAPPEAR_HN
            shown = exposure.blocked(ledger, card.event_id, day, card.revision)
            if shown and not loud:
                continue
            row = {
                "card": card,
                "pick": WeeklyPickV1(
                    card_id=card.card_id,
                    title=card.title_ko,
                    what=card.what[0].text if card.what else None,
                    url=card.sources[0].url if card.sources else None,
                    reappear=shown,
                    stars=stars,
                    delta_7d=delta,
                    delta_days=days,
                    star_history=history,
                    suspect=bool(card.signals and card.signals.suspect),
                    hn_points=hn if isinstance(hn, int) and hn >= 0 else None,
                ),
            }
            if delta is not None and delta >= MIN_RISING_STARS:
                rising.append(row)
            if (row["pick"].hn_points or 0) >= MIN_DISCUSSED_HN:
                discussed.append(row)
    rising.sort(key=lambda row: (-(row["pick"].delta_7d or 0), row["card"].card_id))
    discussed.sort(key=lambda row: (-row["pick"].hn_points, row["card"].card_id))
    groups = [
        WeeklyDigestV1(product=product[:200], **group)
        for product, group in sorted(digest.items())
    ][:30]
    return (
        week,
        start,
        end,
        rising[:RISING_CANDIDATES],
        discussed[:DISCUSSED_CANDIDATES],
        groups,
    )


def fallback(rising, discussed, digest):
    """Signal order without a model: suspect repositories never rise."""
    picked = [row["pick"] for row in rising if not row["pick"].suspect][:5]
    return picked, _unseen([row["pick"] for row in discussed], picked)[:5], digest


def _unseen(discussed, rising):
    """An item featured as rising is not repeated as discussed."""
    shown = {pick.card_id for pick in rising}
    return [pick for pick in discussed if pick.card_id not in shown]


def _quoted(command, card):
    return any(command in claim.text for claim in card.claims)


def _payload(rising, discussed, digest):
    def row(item):
        card, pick = item["card"], item["pick"]
        return {
            "card_id": card.card_id,
            "title": card.title_ko,
            "what": card.what[0].text[:150] if card.what else "",
            "stars": pick.stars,
            "delta_7d": pick.delta_7d,
            "suspect_reasons": card.signals.suspect_reasons if card.signals else [],
            "hn_points": pick.hn_points,
            "reappear": pick.reappear,
            "evidence": [claim.text[:200] for claim in card.claims[:3]],
        }

    return {
        "rising": [row(item) for item in rising],
        "discussed": [row(item) for item in discussed],
        "digest": [
            {"product": group.product, "change_count": len(group.changes)}
            for group in digest
        ],
    }


def _fit(payload, instructions, count, limit):
    """Drop the weakest candidates until the chief call fits its input limit."""
    for name in ("discussed", "rising"):
        while payload[name] and count(instructions, payload) > limit:
            payload[name].pop()
    return payload


def edit(evaluator, rising, discussed, digest, *, call_agent, count, limit):
    """Ask the weekly chief; return (rising, discussed, digest) or raise ValueError."""
    instructions = PROMPT.read_text(encoding="utf-8")
    payload = _fit(_payload(rising, discussed, digest), instructions, count, limit)
    answer = call_agent(
        evaluator, "chief", instructions, payload, ChiefWeekly, lane="weekly"
    )
    if answer is None:
        raise ValueError(evaluator.last_failure or "api_error")
    by_section = {
        name: {
            row["card"].card_id: row
            for row in rows
            if row["card"].card_id in {item["card_id"] for item in payload[name]}
        }
        for name, rows in (("rising", rising), ("discussed", discussed))
    }
    picked_rising = []
    for entry in answer.rising:
        row = by_section["rising"].get(entry.card_id)
        if row is None:
            continue
        command = entry.try_command
        if command and not _quoted(command, row["card"]):
            command = None
        picked_rising.append(
            row["pick"].model_copy(
                update={"reason": entry.reason, "try_command": command}
            )
        )
    picked_discussed = [
        by_section["discussed"][entry.card_id]["pick"].model_copy(
            update={"reason": entry.reason}
        )
        for entry in answer.discussed
        if entry.card_id in by_section["discussed"]
    ]
    summaries = {entry.product: entry.summary for entry in answer.digest}
    groups = [
        group.model_copy(update={"summary": summaries.get(group.product)})
        for group in digest
    ]
    picked_rising = picked_rising[:5]
    return picked_rising, _unseen(picked_discussed, picked_rising)[:5], groups


REASONS = {
    "price_unknown": "price_unknown",
    "budget": "budget",
    "schema_error": "schema",
    "input_too_large": "input_too_large",
}


def publish_weekly(data, day, *, config, evaluator_factory=None, lookup=None):
    """Publish last week's edition once; return an outcome word."""
    if not lane_filter_enabled(config):
        return "disabled"
    week, _, _ = covered_week(day)
    key = weekly_path(week)
    with transaction(data, editorial=True) as stage:
        research = validate_snapshot(data).published
        if research is None:
            return "no_research"
        try:
            previous = EditorialManifestV1.model_validate_json(
                (data / EDITORIAL_MANIFEST).read_bytes()
            )
        except (OSError, ValueError):
            return "no_editorial"
        if key in previous.files:
            return "exists"
        cards = {
            card.card_id: card
            for briefing in _briefings(data, research)
            for card in briefing.cards
        }
        validate_editorial(data, research, cards)
        ledger = exposure.load(data)
        week, start, end, rising, discussed, digest = collect(
            data, research, day, lookup=lookup, ledger=ledger
        )
        reason = None
        if evaluator_factory is None:
            picks = fallback(rising, discussed, digest)
        else:
            from .sdk import EDITORIAL_MAX_INPUT_TOKENS, _input_tokens, call_agent

            evaluator = evaluator_factory()
            try:
                picks = edit(
                    evaluator,
                    rising,
                    discussed,
                    digest,
                    call_agent=call_agent,
                    count=_input_tokens,
                    limit=EDITORIAL_MAX_INPUT_TOKENS,
                )
            except ValueError as exc:
                reason = REASONS.get(str(exc), "call_failed")
                print(f"weekly_chief_failed {reason}", file=sys.stderr)
                picks = fallback(rising, discussed, digest)
        edition = EditionWeeklyV1(
            schema_version="edition-weekly-1.0",
            week=week,
            range_start=start,
            range_end=end,
            generated_at=datetime.now(UTC),
            rising=picks[0],
            discussed=picks[1],
            digest=picks[2],
            fallback=evaluator_factory is None or reason is not None,
            fallback_reason=reason,
        )
        for path in previous.files:
            (stage / path).parent.mkdir(parents=True, exist_ok=True)
            copyfile(data / path, stage / path)
        write_json_atomic(stage / key, edition.model_dump(mode="json"))
        items = [
            (cards[pick.card_id].event_id, section, cards[pick.card_id].revision)
            for section, picks_ in (
                ("rising", edition.rising),
                ("discussed", edition.discussed),
            )
            for pick in picks_
        ] + [
            (cards[card_id].event_id, "digest", cards[card_id].revision)
            for group in edition.digest
            for card_id in group.card_ids
        ]
        ledger = exposure.record(
            ledger, lane="weekly", edition=week, day=day, items=items
        )
        files = {
            **previous.files,
            key: sha256((stage / key).read_bytes()).hexdigest(),
            exposure.EXPOSURE_PATH: exposure.write(stage, ledger),
        }
        manifest = previous.model_copy(update={"files": files})
        write_json_atomic(stage / EDITORIAL_MANIFEST, manifest.model_dump(mode="json"))
        validate_editorial(stage, research, cards, source_root=data)
    return "fallback" if edition.fallback else "ok"
