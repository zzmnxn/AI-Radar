"""Run Curator and Editor against a verified snapshot in isolated shadow output."""

import json
import sys
from datetime import UTC, date, datetime
from decimal import Decimal
from fcntl import LOCK_EX, flock
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from urllib.parse import urlsplit

from pydantic import Field, ValidationError

from ..models import Contract, ResearchCard, Tier
from ..publish import EDITORIAL_MANIFEST, injection, transaction
from ..research_select import SECURITY, _tier, load_research_settings
from ..slice import validate_snapshot
from ..storage import write_json_atomic
from . import exposure
from .build import _briefings, _today_cards, bare_repo, check_editorial
from .models import (
    ARCHIVE_PATH,
    MANIFEST_PATH,
    EditorialActionV1,
    EditorialArchiveV1,
    EditorialFeedV1,
    EditorialId,
    EditorialIds,
    EditorialStoryV1,
    EditorialTechV1,
    ShortEditorialText,
    research_history_sha256,
    validate_editorial,
)

MAX_STORIES = 5
REPLAY_VERSION = "recorded-shadow-2"
RETRYABLE = {"budget", "api_error", "rate_limited", "timeout"}


class CuratorSelection(Contract):
    ranked_card_ids: EditorialIds
    # One short line per pick, in the same order; shown in the run log only.
    reasons: list[str] = Field(default_factory=list, max_length=20)


class ChiefTier(Contract):
    card_id: EditorialId
    tier: Tier


class ChiefPick(Contract):
    card_id: EditorialId
    reason: ShortEditorialText


class ChiefDaily(Contract):
    # Structured Outputs requires fixed object keys. The public feed uses a map.
    tiers: list[ChiefTier]
    ranked: list[ChiefPick] = Field(max_length=10)
    action_needed: list[EditorialActionV1]


class ChiefFailure(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"Chief failed: {code}")


def _chief_result(selection, candidates, settings=None):
    if settings is None:
        settings = load_research_settings(
            Path(__file__).resolve().parents[2] / "config"
        )
    cards = {card.card_id: card for card in candidates}
    tiers = {key: card.tier for key, card in cards.items()}
    picks, actions, overrides = {}, [], []

    def known(key):
        if key not in cards:
            print(f"chief_unknown_card {key}", file=sys.stderr)
            return False
        return True

    for entry in selection.tiers:
        if not known(entry.card_id):
            continue
        card = cards[entry.card_id]
        proposed = tier = entry.tier
        if tier == "must_know":
            if card.category == SECURITY:
                tier = _tier(card, card.score, settings)
            if tier == "must_know" and card.verification == "partial":
                tier = "worth_trying"
        if tier != proposed:
            override = {"card_id": card.card_id, "proposed": proposed, "tier": tier}
            overrides.append(override)
            print(f"chief_overrides {override}", file=sys.stderr)
        tiers[card.card_id] = tier
    for entry in selection.ranked:
        if known(entry.card_id):
            picks.setdefault(entry.card_id, entry.reason)
    seen_actions = set()
    for entry in selection.action_needed:
        if known(entry.card_id) and entry.card_id not in seen_actions:
            actions.append(entry)
            seen_actions.add(entry.card_id)
    return tiers, picks, actions, overrides


class RecordedResponses(Contract):
    curator: CuratorSelection
    editor: dict[str, object]


class EditorStories(Contract):
    stories: list[EditorialStoryV1]


def _supported(card):
    return {claim.claim_id for claim in card.claims if claim.status == "supported"}


def _first(sentences, limit):
    return sentences[0].text[:limit] if sentences else ""


def _candidates(cards, lookup):
    """What the curator judges from: the content, the source and the reaction."""
    rows = []
    for card in cards:
        row = card.model_dump(
            mode="json",
            include={
                "card_id",
                "title_ko",
                "tier",
                "score",
                "interest_fit",
                "category",
                "verification",
            },
        )
        url = str(card.sources[0].url) if card.sources else ""
        row.update(
            what=_first(card.what, 150),
            why=_first(card.why, 100),
            source=urlsplit(url).netloc,
            agents=len({found.agent for found in card.found_by}),
        )
        if lookup and url:
            row.update(trusted=lookup(url) is True, **lookup.reaction(url))
        # Stars say something only when the repository itself is the news.
        if card.signals and bare_repo(url):
            row.update(card.signals.model_dump(exclude_none=True))
        rows.append(row)
    return rows


def _fit_input(candidates, instructions, count, limit):
    """Fit the chief call into its input limit.

    Long fields are shortened first, keeping the start of `what`. If that is not
    enough, the lowest formula scores are left out; those cards keep their
    provisional Research tier because the chief never sees them.
    """

    def fits(rows):
        return count(instructions, {"candidates": rows}) <= limit

    for name, size in (("why", 0), ("what", 80)):
        if fits(candidates):
            return candidates
        for row in candidates:
            row[name] = row[name][:size]
    kept = list(candidates)
    lowest = sorted(kept, key=lambda row: (row.get("score", 0), row.get("card_id", "")))
    for row in lowest:
        if fits(kept):
            break
        kept.remove(row)
    return kept


def _story_error(story, card, cards, technology):
    if story.primary_card_id != card.card_id or story.technology_id != technology:
        return "candidate_mismatch"
    if set(story.source_card_ids + story.related_card_ids) - cards.keys():
        return "unknown_card_id"
    supported = set().union(*(_supported(cards[key]) for key in story.source_card_ids))
    if story.claim_ids() - supported:
        return "unknown_claim_id"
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
    return _run_shadow(data, output, day, recorded=recorded)


def run_live_shadow(
    data: Path,
    evaluator,
    output: Path,
    day: date | None = None,
    *,
    lookup=None,
    filter_lanes=False,
):
    staging = data / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    with (staging / "publish.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        return _run_shadow(
            data,
            output,
            day,
            evaluator=evaluator,
            lookup=lookup,
            filter_lanes=filter_lanes,
        )


def _run_shadow(
    data,
    output,
    day,
    *,
    recorded=None,
    evaluator=None,
    reuse_report=True,
    lookup=None,
    filter_lanes=False,
):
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
    if recorded is not None:
        raw = recorded.read_bytes()
        version = REPLAY_VERSION
    else:
        from .sdk import (
            EDITORIAL_MAX_INPUT_TOKENS,
            EDITORIAL_SDK_VERSION,
            _input_tokens,
            call_agent,
        )

        prompts = Path(__file__).resolve().parents[2] / "prompts/editorial"
        curator = (prompts / "curator.md").read_text()
        editor = (prompts / "editor.md").read_text()
        raw = json.dumps(
            [
                curator,
                editor,
                evaluator.config.model_for("chief"),
                evaluator.config.model_for("editor"),
                filter_lanes,
                ChiefDaily.model_json_schema(),
                EditorStories.model_json_schema(),
            ]
        ).encode()
        version = f"live-shadow-3:{EDITORIAL_SDK_VERSION}"
    fingerprint = sha256(
        f"{version}:{day}:{research_history_sha256(research)}:"
        f"{sha256((data / MANIFEST_PATH).read_bytes()).hexdigest()}:{sha256(raw).hexdigest()}".encode()
    ).hexdigest()
    path = output / f"{day}.json"
    try:
        cached = json.loads(path.read_bytes())
        if (
            reuse_report
            and cached["fingerprint"] == fingerprint
            and not cached.get("retryable")
        ):
            EditorialFeedV1.model_validate(cached["feed"])
            return path, True
    except (OSError, ValueError, KeyError, TypeError):
        pass

    injection("editorial")
    cards = {
        card.card_id: card
        for briefing in briefings
        if briefing.date <= day
        for card in briefing.cards
        if isinstance(card, ResearchCard)
    }
    technologies = {}
    for name in published.files:
        if name.startswith("editorial/tech/"):
            detail = EditorialTechV1.model_validate_json((data / name).read_bytes())
            technologies.update(
                (article.card_id, detail.technology_id) for article in detail.articles
            )

    stories, dropped = [], []
    seen_events, seen_stories = set(), set()

    today = _today_cards(latest, filter_lanes)
    before = evaluator.budget_state() if evaluator else None
    progress_path = output / f"{day}.live-progress.json"
    progress = {
        "fingerprint": fingerprint,
        "editor": {},
        "model_calls": 0,
        "estimated_usd": "0",
    }
    if evaluator:
        try:
            prior = json.loads(progress_path.read_bytes())
            if prior["fingerprint"] == fingerprint and isinstance(
                prior["editor"], dict
            ):
                progress = prior
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def checkpoint():
        nonlocal before
        after = evaluator.budget_state()
        progress["model_calls"] += after.calls - before.calls
        progress["estimated_usd"] = str(
            Decimal(progress["estimated_usd"])
            + after.estimated_usd
            - before.estimated_usd
        )
        write_json_atomic(progress_path, progress)
        before = after

    tiers = actions = None
    picks, overrides = {}, []
    trimmed = 0
    if recorded is not None:
        responses = RecordedResponses.model_validate_json(raw)
        ranked = responses.curator.ranked_card_ids
    else:
        eligible = today
        candidates = (
            []
            if "curator" in progress
            else _fit_input(
                _candidates(eligible, lookup),
                curator,
                _input_tokens,
                EDITORIAL_MAX_INPUT_TOKENS,
            )
        )
        if "curator" in progress:
            selection = ChiefDaily.model_validate(progress["curator"])
            trimmed = progress.get("chief_trimmed", 0)
        elif candidates:
            trimmed = len(eligible) - len(candidates)
            if trimmed:
                print(f"chief_trimmed {trimmed}", file=sys.stderr)
            selection = call_agent(
                evaluator,
                "curator",
                curator,
                {"candidates": candidates},
                ChiefDaily,
            )
        else:
            selection = ChiefDaily(tiers=[], ranked=[], action_needed=[])
        if selection is None:
            code = evaluator.last_failure or "api_error"
            progress["curator_error"] = code
            checkpoint()
            raise ChiefFailure(code)
        tiers, picks, actions, overrides = _chief_result(selection, eligible)
        ranked = [
            key for key in picks if key in technologies and _supported(cards[key])
        ]
        progress.pop("curator_error", None)
        progress["curator"] = selection.model_dump(mode="json")
        progress["chief_trimmed"] = trimmed
        checkpoint()
    if set(ranked) - {card.card_id for card in today}:
        raise ValueError("Curator selected a card outside the target briefing")

    def edit(candidate_ids):
        if not candidate_ids:
            return
        contexts = {}
        if recorded is not None:
            answers = responses.editor
        else:
            payload = []
            for key in candidate_ids:
                card = cards[key]
                related = [
                    other.card_id
                    for other in reversed(cards.values())
                    if other.card_id != key
                    and technologies.get(other.card_id) == technologies[key]
                ]
                context = [key]
                if card.update_of in cards and card.update_of != key:
                    context.append(card.update_of)
                context.extend(
                    candidate for candidate in related if candidate not in context
                )
                contexts[key] = context[:4]
                inputs = [cards[candidate] for candidate in contexts[key]]
                payload.append(
                    {
                        "primary_card_id": key,
                        "technology_id": technologies[key],
                        "cards": [
                            {
                                "card_id": item.card_id,
                                "title_ko": item.title_ko,
                                "update_of": item.update_of,
                                "claims": [
                                    {"claim_id": claim.claim_id, "text": claim.text}
                                    for claim in item.claims
                                    if claim.status == "supported"
                                ],
                            }
                            for item in inputs
                        ],
                    }
                )
            pending = [
                row
                for row in payload
                if row["primary_card_id"] not in progress["editor"]
            ]
            failures = {}
            if pending:
                batch = call_agent(
                    evaluator, "editor", editor, {"candidates": pending}, EditorStories
                )
                returned = (
                    {story.primary_card_id: story for story in batch.stories}
                    if batch
                    else {}
                )
                for row in pending:
                    key = row["primary_card_id"]
                    if key in returned:
                        progress["editor"][key] = {
                            "story": returned[key].model_dump(mode="json")
                        }
                    else:
                        code = (
                            (evaluator.last_failure or "api_error")
                            if batch is None
                            else "empty_output"
                        )
                        if code in RETRYABLE:
                            failures[key] = code
                        else:
                            progress["editor"][key] = {"code": code}
                checkpoint()
        for key in candidate_ids:
            if recorded is None:
                entry = progress["editor"].get(key, {})
                if "story" not in entry:
                    dropped.append(
                        {"card_id": key, "code": failures.get(key) or entry["code"]}
                    )
                    continue
                value = entry["story"]
            else:
                value = answers.get(key)
            if value is None:
                dropped.append({"card_id": key, "code": "empty_output"})
                continue
            try:
                story = EditorialStoryV1.model_validate(value)
            except ValidationError:
                dropped.append({"card_id": key, "code": "schema_invalid"})
                continue
            error = _story_error(story, cards[key], cards, technologies.get(key))
            if recorded is None and set(
                story.source_card_ids + story.related_card_ids
            ) - set(contexts[key]):
                error = "unknown_card_id"
            if not error and (
                story.story_id in seen_stories or cards[key].event_id in seen_events
            ):
                error = "duplicate_story"
            if error:
                dropped.append(
                    {"card_id": key, "story_id": story.story_id, "code": error}
                )
                continue
            if recorded is None:
                story = story.model_copy(
                    update={"why_source": "chief", "why_reason": picks[key]}
                )
            stories.append(story)
            seen_events.add(cards[key].event_id)
            seen_stories.add(story.story_id)

    if recorded is None:
        for key in ranked[:MAX_STORIES]:
            edit([key])
    else:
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
        tiers=tiers,
        action_needed=actions,
        fallback=False if recorded is None else None,
    )
    baseline_path = f"editorial/feeds/{day}.json"
    baseline = (
        EditorialFeedV1.model_validate_json((data / baseline_path).read_bytes())
        if baseline_path in published.files
        else None
    )
    write_json_atomic(
        path,
        {
            "fingerprint": fingerprint,
            "mode": "recorded" if recorded is not None else "live",
            "model_calls": progress["model_calls"],
            "estimated_usd": progress["estimated_usd"],
            "baseline_card_ids": [story.primary_card_id for story in baseline.stories]
            if baseline
            else None,
            "retryable": any(row["code"] in RETRYABLE for row in dropped),
            "dropped": dropped,
            "chief_overrides": overrides,
            "chief_trimmed": trimmed,
            "feed": feed.model_dump(mode="json"),
        },
    )
    return path, False


def publish_agent_feed(
    data, output, day, evaluator_factory, *, lookup=None, filter_lanes=False
):
    """Promote a verified live result under the Editorial publication lock."""
    with transaction(data, editorial=True) as stage:
        research = validate_snapshot(data).published
        if not research or (day is not None and day != research.date):
            raise ValueError("Agent publication requires the latest Research date")
        previous = check_editorial(data, research)
        if previous.editorial_run_id.startswith(
            "agent-"
        ) and previous.source_history_sha256 == research_history_sha256(research):
            return "skipped"
        # Re-run evidence checks on checkpointed answers before they become public.
        feed_key = f"editorial/feeds/{research.date}.json"
        outcome = "ok"
        try:
            path, _ = _run_shadow(
                data,
                output,
                research.date,
                evaluator=evaluator_factory(),
                reuse_report=False,
                lookup=lookup,
                filter_lanes=filter_lanes,
            )
        except ChiefFailure as exc:
            reason = {
                "price_unknown": "price_unknown",
                "budget": "budget",
                "schema_error": "schema",
                "input_too_large": "input_too_large",
                "schema_invalid": "schema",
            }.get(exc.code, "call_failed")
            print(f"chief_failed {reason}", file=sys.stderr)
            feed = EditorialFeedV1.model_validate_json((data / feed_key).read_bytes())
            feed = feed.model_copy(update={"fallback": True, "fallback_reason": reason})
            run_id = previous.editorial_run_id
            outcome = "baseline_retained"
        else:
            result = json.loads(path.read_bytes())
            feed = EditorialFeedV1.model_validate(result["feed"])
            if result["retryable"] or (feed.dropped_count and not feed.stories):
                return "baseline_retained"
            run_id = "agent-" + result["fingerprint"]

        for key in previous.files:
            if key != feed_key:
                (stage / key).parent.mkdir(parents=True, exist_ok=True)
                copyfile(data / key, stage / key)
        write_json_atomic(
            stage / feed_key,
            feed.model_copy(update={"editorial_run_id": run_id}).model_dump(
                mode="json"
            ),
        )
        files = {
            **previous.files,
            feed_key: sha256((stage / feed_key).read_bytes()).hexdigest(),
        }
        if outcome == "ok" and feed.tiers:
            archive_path = stage / ARCHIVE_PATH
            archive = EditorialArchiveV1.model_validate_json(archive_path.read_bytes())
            for item in archive.items:
                if item.representative_card_id in feed.tiers:
                    item.tier = feed.tiers[item.representative_card_id]
            write_json_atomic(archive_path, archive.model_dump(mode="json"))
            files[ARCHIVE_PATH] = sha256(archive_path.read_bytes()).hexdigest()
        if outcome == "ok":
            today = {
                card.card_id: card
                for card in _briefings(data, research)[-1].cards
                if isinstance(card, ResearchCard)
            }
            exposure.carry_forward(data, stage, previous.files)
            ledger = exposure.record(
                exposure.load(stage),
                lane="daily",
                edition=feed.date.isoformat(),
                day=feed.date,
                items=exposure.daily_items(feed, today),
            )
            files[exposure.EXPOSURE_PATH] = exposure.write(stage, ledger)
        manifest = previous.model_copy(
            update={
                "editorial_run_id": run_id,
                "source_history_sha256": research_history_sha256(research),
                "published_at": datetime.now(UTC),
                "files": files,
            }
        )
        write_json_atomic(stage / EDITORIAL_MANIFEST, manifest.model_dump(mode="json"))
        cards = {
            card.card_id: card
            for briefing in _briefings(data, research)
            for card in briefing.cards
        }
        validate_editorial(stage, research, cards, source_root=data)
    return outcome
