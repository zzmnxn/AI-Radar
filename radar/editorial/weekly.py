"""This week's edition: rising tools, widely discussed posts and a change digest.

It runs inside the daily run as its own Editorial transaction. Every day from
Monday it publishes last ISO week's edition unless that file already exists,
so a missed Monday is retried until Sunday (J-02, E-01).
"""

import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from urllib.parse import urlsplit

from pydantic import Field, TypeAdapter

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
    WeeklyResurgingV1,
    validate_editorial,
)

RISING_CANDIDATES = 40
DISCUSSED_CANDIDATES = 20
MIN_RISING_STARS = 100
MIN_DISCUSSED_HN = 100
REAPPEAR_STARS = 1000
REAPPEAR_HN = 200
# A tool introduced earlier that is speeding up again.
RESURGING_WINDOW_DAYS = 56
MIN_RESURGING_STARS = 300
RESURGING_RATIO = 2
MAX_RESURGING = 3
MAX_DIGEST_GROUPS = 100
# The chief writes summaries for the largest groups only, to fit its output limit.
MAX_DIGEST_SUMMARIES = 12
CHIEF_CHANGES = 3
RELEASE_URL = re.compile(
    r"/releases?(/|$|\.|#)|change-?log|release[-_]?notes|releaselog"
    r"|/security/advisories/",
    re.IGNORECASE,
)
SHORT_TEXT = TypeAdapter(ShortEditorialText)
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


def _stars(data, day, days=8):
    """Star counts measured on `day` and the days before it, `days` in all."""
    snapshots = {}
    for offset in range(days):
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


def _short(text):
    """The text cut to the public limit, or None when the edition would reject it."""
    try:
        return SHORT_TEXT.validate_python(text.strip()[:200])
    except ValueError:
        return None


def _bare_repo(url):
    parts = urlsplit(str(url))
    return parts.hostname == "github.com" and len(parts.path.strip("/").split("/")) == 2


def _is_change(card):
    """A release, update or feature of a product, on either lane.

    A card that only links repository home pages introduces a tool instead.
    """
    if card.digest_only:
        return True
    if all(_bare_repo(source.url) for source in card.sources):
        return False
    return bool(card.changes) or any(
        RELEASE_URL.search(str(source.url)) for source in card.sources
    )


def _product(card):
    """Return (name, is_repository).

    The repository of the first release link names the product. A later link
    counts only when the first tag names the same tool, because a card may cite
    another product's release.
    """
    first = min(
        card.sources, key=lambda source: not RELEASE_URL.search(str(source.url))
    )
    if repo := repo_key(first.url):
        return repo, True
    tags = [
        short
        for tag in card.tags
        if not tag.startswith("CVE-") and (short := _short(tag))
    ]
    # A tag that opens the title names the product; others are often topics.
    opening = [tag for tag in tags if _opens(card.title_ko, tag)]
    name = max(opening, key=len) if opening else next(iter(tags), None)
    for source in card.sources:
        repo = repo_key(source.url)
        if repo and name and _slug(repo) == _slug(name):
            return repo, True
    return name or urlsplit(str(card.sources[0].url)).hostname, False


def _slug(name):
    slug = re.sub(r"[\W_]", "", name.rsplit("/", 1)[-1].lower())
    return slug.removesuffix("cli") or slug


def _opens(title, tag):
    """Whether the title starts with this whole word (a Korean particle may follow)."""
    after = title[len(tag) : len(tag) + 1]
    return title.lower().startswith(tag.lower()) and not (
        after.isascii() and after.isalnum()
    )


def _change_rows(cards):
    """One row per changed card, with tags joined to the matching repository."""
    rows = []
    for card in cards:
        texts = card.changes or card.what[:1]
        lines = [line for text in texts if (line := _short(text.text))]
        if lines:
            product, is_repo = _product(card)
            rows.append(
                {
                    "product": product,
                    "is_repo": is_repo,
                    "card_id": card.card_id,
                    "lines": lines,
                    "url": card.sources[0].url,
                }
            )
    names = {}
    for row in sorted(rows, key=lambda row: (not row["is_repo"], row["product"])):
        name = names.setdefault(_slug(row["product"]), row["product"])
        # Two repositories may share a name; only tags are folded into one.
        if not row["is_repo"]:
            row["product"] = name
    return rows


def _group(rows, *, without=frozenset(), summaries=None):
    """Group change rows by product, busiest first."""
    groups = {}
    for row in rows:
        if row["card_id"] in without:
            continue
        group = groups.setdefault(
            row["product"], {"card_ids": [], "changes": [], "urls": []}
        )
        group["card_ids"].append(row["card_id"])
        group["urls"].append(row["url"])
        group["changes"] += row["lines"]
    ordered = sorted(
        groups.items(),
        key=lambda item: (
            -len(item[1]["card_ids"]),
            -len(item[1]["changes"]),
            item[0],
        ),
    )
    return [
        WeeklyDigestV1(product=product, summary=(summaries or {}).get(product), **group)
        for product, group in ordered[:MAX_DIGEST_GROUPS]
    ]


def collect(data, research, day, *, lookup=None, ledger=None):
    """Return (week, start, end, rising, discussed, change rows) candidates."""
    week, start, end = covered_week(day)
    snapshots = _stars(data, day)
    ledger = ledger or exposure.empty()
    rising, discussed, changed = [], [], {}
    seen = set()  # Event ids also link unrelated cards, so changes go by card.
    for briefing in _briefings(data, research):
        if not start <= briefing.date <= end:
            continue
        for card in briefing.cards:
            if not isinstance(card, ResearchCard):
                continue
            if _is_change(card):
                changed[card.card_id] = card
            if card.lane != "weekly" or card.event_id in seen:
                continue
            seen.add(card.event_id)
            if card.digest_only:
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
    return (
        week,
        start,
        end,
        rising[:RISING_CANDIDATES],
        discussed[:DISCUSSED_CANDIDATES],
        _change_rows(changed.values()),
    )


def _repo(card):
    return next((key for source in card.sources if (key := repo_key(source.url))), None)


def _near(snapshots, day, repo, back):
    """(days back, stars) from the snapshot `back` days ago, or one day off it.

    Snapshots after `day` are never read, and the older neighbour wins a tie.
    """
    for offset in (back, back + 1, back - 1):
        if offset >= 0:
            count = snapshots.get(day - timedelta(days=offset), {}).get(repo)
            if isinstance(count, int):
                return offset, count
    return None


def resurging(briefings, day, snapshots, *, skip_repos=frozenset(), skip_cards=()):
    """Tools introduced before the covered week that are speeding up again.

    The daily gain of the last week, as seven days, must reach the floor and be
    twice that of the week before. A missing snapshot may be a day off.
    """
    range_start = covered_week(day)[1]
    first, suspect = {}, set()
    for briefing in sorted(briefings, key=lambda briefing: briefing.date):
        if briefing.date > day:
            continue
        for card in briefing.cards:
            if repo := _repo(card):
                first.setdefault(repo, (briefing.date, card))
                signals = getattr(card, "signals", None)
                if signals and signals.suspect:
                    suspect.add(repo)
    found = []
    for repo, (introduced, card) in first.items():
        if (
            introduced >= range_start
            or (day - introduced).days > RESURGING_WINDOW_DAYS
            or repo in skip_repos
            or repo in suspect
            or card.card_id in skip_cards
        ):
            continue
        points = [_near(snapshots, day, repo, back) for back in (0, 7, 14)]
        if None in points:
            continue
        (at, stars), (mid, week_ago), (old, two_weeks_ago) = points
        gain, days = stars - week_ago, mid - at
        before, before_days = week_ago - two_weeks_ago, old - mid
        # Daily averages compared by cross-multiplying, so boundaries are exact.
        if (
            gain * 7 < MIN_RESURGING_STARS * days
            or gain * before_days < RESURGING_RATIO * before * days
        ):
            continue
        signals = getattr(card, "signals", None)
        found.append(
            WeeklyResurgingV1(
                repo=repo,
                title=card.title_ko,
                card_id=card.card_id,
                first_seen=introduced,
                stars_then=signals.stars if signals else None,
                stars=stars,
                delta_7d=round(gain * 7 / days),
                prev_delta_7d=round(before * 7 / before_days),
            )
        )
    found.sort(key=lambda item: (-item.delta_7d, item.repo))
    return found[:MAX_RESURGING]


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
            {
                "product": group.product,
                "change_count": len(group.changes),
                "changes": [line[:120] for line in group.changes[:CHIEF_CHANGES]],
            }
            for group in digest[:MAX_DIGEST_SUMMARIES]
        ],
    }


def _fit(payload, instructions, count, limit):
    """Drop digest detail, then the weakest candidates, to fit the input limit."""
    for group in reversed(payload["digest"]):
        if count(instructions, payload) <= limit:
            return payload
        group["changes"] = []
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
        briefings = _briefings(data, research)
        cards = {card.card_id: card for brief in briefings for card in brief.cards}
        validate_editorial(data, research, cards)
        ledger = exposure.load(data)
        week, start, end, rising, discussed, changed = collect(
            data, research, day, lookup=lookup, ledger=ledger
        )
        digest = _group(changed)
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
        # A card featured above is not repeated in the product changes.
        featured = {pick.card_id for pick in (*picks[0], *picks[1])}
        summaries = {group.product: group.summary for group in picks[2]}
        # Resurging tools skip this week's rising candidates and featured picks.
        listed = [row["card"] for row in rising]
        listed += [cards[card_id] for card_id in featured]
        edition = EditionWeeklyV1(
            schema_version="edition-weekly-1.0",
            week=week,
            range_start=start,
            range_end=end,
            generated_at=datetime.now(UTC),
            rising=picks[0],
            discussed=picks[1],
            resurging=resurging(
                briefings,
                day,
                _stars(data, day, days=16),
                skip_repos={_repo(card) for card in listed},
                skip_cards=featured,
            ),
            digest=_group(changed, without=featured, summaries=summaries),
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
