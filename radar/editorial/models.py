"""Public editorial contracts and offline publication validation."""

import json
import re
from collections.abc import Mapping
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

from ..models import (
    Body,
    Card,
    Contract,
    Plain,
    PublishedSnapshot,
    ResearchCard,
    Tier,
    load_briefing,
)

SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
PUBLIC_PATH = (
    rf"^editorial/(archive\.json|exposure\.json|feeds/{DAY}\.json|tech/{SLUG}\.json"
    r"|weekly/\d{4}-W\d{2}\.json|monthly/\d{4}-\d{2}\.json)$"
)
ARCHIVE_PATH = "editorial/archive.json"
MANIFEST_PATH = "editorial/manifest.json"
EXPOSURE_PATH = "editorial/exposure.json"

EditorialId = Annotated[str, Field(min_length=1, pattern=r"^[a-zA-Z0-9_./:#-]+$")]
TechnologyId = Annotated[
    str,
    Field(
        pattern=r"^(gh:[a-z0-9_.-]+/[a-z0-9_.-]+|site:[a-z0-9.-]+|unresolved:[a-zA-Z0-9_-]+)$"
    ),
]
DetailKey = Annotated[str, Field(pattern=rf"^{SLUG}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Headline = Annotated[str, Field(min_length=1, max_length=60), Plain]
Hook = Annotated[str, Field(min_length=1, max_length=120), Plain]


def _unique_ids(values):
    if len(set(values)) != len(values):
        raise ValueError("duplicate ID")
    return values


def _distinct(values, field):
    if len({getattr(value, field) for value in values}) != len(values):
        raise ValueError(f"duplicate {field}")


EditorialIds = Annotated[
    list[EditorialId],
    AfterValidator(_unique_ids),
    Field(json_schema_extra={"uniqueItems": True}),
]
RequiredEditorialIds = Annotated[EditorialIds, Field(min_length=1)]


class EditorialCitedTextV1(Contract):
    text: Body
    claim_ids: RequiredEditorialIds


class EditorialStoryContentV1(Contract):
    type: Literal["story"]
    paragraphs: list[EditorialCitedTextV1] = Field(min_length=1, max_length=5)


class EditorialChatFactV1(EditorialCitedTextV1):
    speaker: Literal["narrator", "reader"]
    intent: Literal["fact"]


class EditorialChatPromptV1(Contract):
    speaker: Literal["narrator", "reader"]
    intent: Literal["question", "transition"]
    text: Body
    claim_ids: EditorialIds = Field(max_length=0)


class EditorialChatContentV1(Contract):
    type: Literal["chat"]
    messages: list[EditorialChatFactV1 | EditorialChatPromptV1] = Field(
        min_length=2, max_length=8
    )


class EditorialComparisonRowV1(Contract):
    label: Headline
    left: EditorialCitedTextV1
    right: EditorialCitedTextV1


class EditorialComparisonContentV1(Contract):
    type: Literal["comparison"]
    left_label: Headline
    right_label: Headline
    rows: list[EditorialComparisonRowV1] = Field(min_length=1, max_length=5)


ShortEditorialText = Annotated[str, Field(min_length=1, max_length=200), Plain]


class EditorialActionV1(Contract):
    card_id: EditorialId
    action: ShortEditorialText


class EditorialStoryV1(Contract):
    story_id: EditorialId
    technology_id: TechnologyId
    primary_card_id: EditorialId
    source_card_ids: RequiredEditorialIds
    headline: Headline
    hook: Hook
    what: EditorialCitedTextV1
    why: EditorialCitedTextV1 | None
    content: Annotated[
        EditorialStoryContentV1 | EditorialChatContentV1 | EditorialComparisonContentV1,
        Field(discriminator="type"),
    ]
    related_card_ids: EditorialIds = Field(max_length=3)
    why_source: Literal["chief", "rule"] | None = None
    why_reason: ShortEditorialText | None = None

    @model_validator(mode="after")
    def primary_card_is_a_source(self):
        if self.primary_card_id not in self.source_card_ids:
            raise ValueError("primary_card_id must be in source_card_ids")
        return self

    def claim_ids(self):
        rows = [self.what]
        if self.why is not None:
            rows.append(self.why)
        match self.content:
            case EditorialStoryContentV1(paragraphs=paragraphs):
                rows.extend(paragraphs)
            case EditorialChatContentV1(messages=messages):
                rows.extend(message for message in messages if message.intent == "fact")
            case EditorialComparisonContentV1(rows=comparisons):
                rows.extend(
                    side for row in comparisons for side in (row.left, row.right)
                )
        return {claim_id for row in rows for claim_id in row.claim_ids}


class EditorialFeedV1(Contract):
    schema_version: Literal["editorial-1.0"]
    date: date
    source_run_id: EditorialId
    source_sha256: Digest
    editorial_run_id: EditorialId
    generated_at: AwareDatetime
    stories: list[EditorialStoryV1] = Field(
        max_length=5, json_schema_extra={"uniqueItems": True}
    )
    dropped_count: int = Field(ge=0)
    tiers: dict[str, Tier] | None = None
    action_needed: list[EditorialActionV1] | None = None
    fallback: bool | None = None
    fallback_reason: (
        Literal["price_unknown", "budget", "schema", "input_too_large", "call_failed"]
        | None
    ) = None

    @field_validator("stories")
    @classmethod
    def unique_stories(cls, stories):
        _distinct(stories, "story_id")
        _distinct(stories, "primary_card_id")
        return stories


def research_history_sha256(research: PublishedSnapshot) -> str:
    inputs = "".join(
        f"{path}:{digest}\n"
        for path, digest in sorted(research.files.items())
        if path.startswith("briefings/")
    )
    return sha256(inputs.encode()).hexdigest()


WeekKey = Annotated[str, Field(pattern=r"^\d{4}-W\d{2}$")]


class WeeklyPickV1(Contract):
    card_id: EditorialId
    # Copied from the card so the page need not load the week's briefings.
    # Research cards do not limit these, so a strict type would fail the edition.
    title: str | None = None
    what: str | None = None
    url: HttpUrl | None = None
    reason: ShortEditorialText | None = None
    # Only an install command quoted verbatim in the card's evidence.
    try_command: ShortEditorialText | None = None
    reappear: bool = False
    stars: int | None = Field(default=None, ge=0)
    delta_7d: int | None = None
    # Days the delta really covers; fewer than 7 while star records are young.
    delta_days: int | None = Field(default=None, ge=1, le=7)
    # Daily stars, oldest first; the last minus the first is delta_7d.
    star_history: list[int] = Field(default_factory=list, max_length=8)
    suspect: bool = False
    hn_points: int | None = Field(default=None, ge=0)


class WeeklyResurgingV1(Contract):
    repo: str
    title: str
    card_id: EditorialId
    # The day of the first public card that linked the repository.
    first_seen: date
    stars_then: int | None = Field(default=None, ge=0)
    stars: int = Field(ge=0)
    delta_7d: int
    prev_delta_7d: int


class WeeklyDigestV1(Contract):
    product: ShortEditorialText
    card_ids: EditorialIds = Field(min_length=1)
    changes: list[ShortEditorialText] = Field(default_factory=list)
    urls: list[HttpUrl] = Field(default_factory=list)
    summary: ShortEditorialText | None = None


class EditionWeeklyV1(Contract):
    schema_version: Literal["edition-weekly-1.0"]
    week: WeekKey
    range_start: date
    range_end: date
    generated_at: AwareDatetime
    rising: list[WeeklyPickV1] = Field(max_length=5)
    discussed: list[WeeklyPickV1] = Field(max_length=5)
    digest: list[WeeklyDigestV1] = Field(max_length=100)
    resurging: list[WeeklyResurgingV1] = Field(default_factory=list, max_length=3)
    fallback: bool
    fallback_reason: (
        Literal["price_unknown", "budget", "schema", "input_too_large", "call_failed"]
        | None
    ) = None

    def card_ids(self):
        return [
            *(pick.card_id for pick in (*self.rising, *self.discussed)),
            *(item.card_id for item in self.resurging),
            *(key for group in self.digest for key in group.card_ids),
        ]


class LaneEditionStub(BaseModel):
    """Weekly and monthly editions are validated by their own schema (W10, W13)."""

    model_config = ConfigDict(extra="allow")
    schema_version: str


class EditorialManifestV1(Contract):
    schema_version: Literal["editorial-manifest-1.0"]
    published_date: date
    source_run_id: EditorialId
    source_sha256: Digest
    editorial_run_id: EditorialId
    source_history_sha256: Digest | None = None
    published_at: AwareDatetime
    files: dict[str, Digest] = Field(
        json_schema_extra={"propertyNames": {"pattern": PUBLIC_PATH}}
    )

    @field_validator("files")
    @classmethod
    def valid_feed_dates(cls, files):
        for path in files:
            if not re.fullmatch(PUBLIC_PATH, path):
                raise ValueError("invalid editorial public path")
            if path.startswith("editorial/feeds/"):
                date.fromisoformat(Path(path).stem)
        return files

    @model_validator(mode="after")
    def required_files(self):
        if (
            ARCHIVE_PATH not in self.files
            or _feed_path(self.published_date) not in self.files
        ):
            raise ValueError("files must list archive.json and the published feed")
        return self


CoverageRelation = Literal["first_coverage", "rediscovery", "update"]


class EditorialArchiveItemV1(Contract):
    item_id: EditorialId
    type: Literal["technology_coverage"]
    technology_id: TechnologyId
    representative_card_id: EditorialId
    headline: Body
    category: Body
    briefing_date: date
    coverage_count: int = Field(ge=1)
    summary: Body | None = None
    coverage_relation: CoverageRelation | None = None
    detail_key: DetailKey
    tier: Tier | None = None


class EditorialArchiveV1(Contract):
    schema_version: Literal["editorial-archive-1.0"]
    items: list[EditorialArchiveItemV1]
    aliases: dict[str, TechnologyId] = Field(default_factory=dict)

    @field_validator("items")
    @classmethod
    def unique_items(cls, items):
        for field in ("item_id", "technology_id", "detail_key"):
            _distinct(items, field)
        return items

    @model_validator(mode="after")
    def alias_targets(self):
        ids = {item.technology_id for item in self.items}
        if self.aliases.keys() & ids or set(self.aliases.values()) - ids:
            raise ValueError("aliases must redirect old IDs to active technologies")
        return self


class EditorialArticleV1(Contract):
    card_id: EditorialId
    date: date
    relation: CoverageRelation


class EditorialRelationV1(Contract):
    relation_id: EditorialId
    type: Literal["same_product", "rediscovery", "update", "related", "alternative"]
    source_id: EditorialId
    target_id: EditorialId
    status: Literal["proposed", "verified", "rejected"]
    evidence_urls: list[HttpUrl]
    decision_version: EditorialId | None

    @model_validator(mode="after")
    def evidence_for_confirmed_relation(self):
        if self.source_id == self.target_id:
            raise ValueError("relation endpoints must differ")
        if self.status == "verified" and self.type in {"same_product", "update"}:
            if not self.evidence_urls or self.decision_version is None:
                raise ValueError(
                    "verified same_product/update requires evidence and decision version"
                )
        return self


class EditorialTechV1(Contract):
    schema_version: Literal["editorial-tech-1.0"]
    technology_id: TechnologyId
    display_name: Body
    canonical_url: HttpUrl | None
    summary: EditorialCitedTextV1 | None
    first_seen_on: date
    last_seen_on: date
    articles: list[EditorialArticleV1] = Field(min_length=1)
    related: list[EditorialRelationV1]
    sources: list[HttpUrl]

    @model_validator(mode="after")
    def article_dates(self):
        _distinct(self.articles, "card_id")
        _distinct(self.related, "relation_id")
        dates = [article.date for article in self.articles]
        if (self.first_seen_on, self.last_seen_on) != (min(dates), max(dates)):
            raise ValueError(
                "first_seen_on and last_seen_on must match the article dates"
            )
        return self


def _feed_path(day):
    return f"editorial/feeds/{day}.json"


def _read(root, path):
    target = root / path
    if target.resolve() != root / path:
        raise ValueError(f"invalid_path file={path}")
    try:
        return target.read_bytes()
    except OSError as error:
        raise ValueError(f"unreadable_file file={path}") from error


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _parse(model, raw, path):
    try:
        return model.model_validate(json.loads(raw, object_pairs_hook=_unique_keys))
    except ValueError as error:
        raise ValueError(f"schema_invalid file={path}") from error


def read_identity_snapshot(root: Path):
    """Recover previous identity evidence without requiring the same Research run."""
    root = root.resolve()
    manifest = _parse(EditorialManifestV1, _read(root, MANIFEST_PATH), MANIFEST_PATH)

    def read_file(path, model):
        raw = _read(root, path)
        if sha256(raw).hexdigest() != manifest.files.get(path):
            raise ValueError(f"hash_mismatch file={path}")
        return _parse(model, raw, path)

    archive = read_file(ARCHIVE_PATH, EditorialArchiveV1)
    prior = {}
    for item in archive.items:
        if item.technology_id.startswith("unresolved:"):
            continue
        detail = read_file(f"editorial/tech/{item.detail_key}.json", EditorialTechV1)
        if detail.technology_id != item.technology_id:
            raise ValueError(f"invalid_detail_ref file={ARCHIVE_PATH}")
        if detail.canonical_url is not None:
            for article in detail.articles:
                prior[article.card_id] = (
                    detail.technology_id,
                    [str(detail.canonical_url)],
                )
    return prior, archive.aliases


def _check_cards(index, ids, path):
    if set(ids) - index.keys():
        raise ValueError(f"unknown_card_id file={path}")


def _check_claims(index, card_ids, claim_ids, path):
    allowed = {
        claim.claim_id
        for card_id in card_ids
        if isinstance(card := index[card_id], ResearchCard)
        for claim in card.claims
    }
    if claim_ids - allowed:
        raise ValueError(f"unknown_claim_id file={path}")


def validate_editorial(
    root: Path,
    research: PublishedSnapshot,
    cards: Mapping[str, Card | ResearchCard],
    *,
    source_root: Path | None = None,
) -> EditorialManifestV1:
    """Validate all files in the Editorial manifest against a public Research snapshot."""
    root = root.resolve()
    source_root = source_root.resolve() if source_root is not None else root
    manifest = _parse(EditorialManifestV1, _read(root, MANIFEST_PATH), MANIFEST_PATH)
    current_feed = _feed_path(manifest.published_date)
    if (manifest.published_date, manifest.source_run_id) != (
        research.date,
        research.run_id,
    ):
        raise ValueError(f"source_mismatch file={MANIFEST_PATH}")

    if (
        manifest.source_history_sha256 is not None
        and manifest.source_history_sha256 != research_history_sha256(research)
    ):
        raise ValueError(f"source_mismatch file={MANIFEST_PATH}")

    feeds, details = {}, {}
    for path, digest in manifest.files.items():
        raw = _read(root, path)
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"hash_mismatch file={path}")

        if path == ARCHIVE_PATH:
            archive = _parse(EditorialArchiveV1, raw, path)
        elif path.startswith("editorial/tech/"):
            details[Path(path).stem] = _parse(EditorialTechV1, raw, path)
        elif path == EXPOSURE_PATH:
            from .exposure import ExposureV1

            _parse(ExposureV1, raw, path)
        elif path.startswith("editorial/weekly/"):
            weekly = _parse(EditionWeeklyV1, raw, path)
            if path != f"editorial/weekly/{weekly.week}.json":
                raise ValueError(f"source_mismatch file={path}")
            _check_cards(cards, weekly.card_ids(), path)
        elif path.startswith("editorial/monthly/"):
            _parse(LaneEditionStub, raw, path)
        else:
            feeds[path] = _parse(EditorialFeedV1, raw, path)

    for path, feed in feeds.items():
        source_path = f"briefings/{feed.date}.json"
        if (
            path != _feed_path(feed.date)
            or research.files.get(source_path) != feed.source_sha256
        ):
            raise ValueError(f"source_mismatch file={path}")
        source = _read(source_root, source_path)
        if sha256(source).hexdigest() != feed.source_sha256:
            raise ValueError(f"source_mismatch file={path}")
        briefing = load_briefing(source)
        if briefing.date != feed.date or briefing.run_id != feed.source_run_id:
            raise ValueError(f"source_mismatch file={path}")
        if path == current_feed and (
            feed.source_sha256 != manifest.source_sha256
            or feed.source_run_id != manifest.source_run_id
            or feed.editorial_run_id != manifest.editorial_run_id
        ):
            raise ValueError(f"source_mismatch file={path}")
        _check_cards(
            {card.card_id: card for card in briefing.cards},
            [*(feed.tiers or {}), *(item.card_id for item in feed.action_needed or [])],
            path,
        )
        for story in feed.stories:
            _check_cards(cards, story.source_card_ids + story.related_card_ids, path)
            _check_claims(cards, story.source_card_ids, story.claim_ids(), path)

    public_files = {
        path.relative_to(root).as_posix()
        for path in (root / "editorial").rglob("*.json")
        if path.is_file()
    }
    if public_files - manifest.files.keys() - {MANIFEST_PATH}:
        raise ValueError(f"unlisted_file file={MANIFEST_PATH}")

    technology_ids = {item.technology_id for item in archive.items}
    for item in archive.items:
        _check_cards(cards, [item.representative_card_id], ARCHIVE_PATH)
        detail = details.get(item.detail_key)
        if (
            detail is None
            or detail.technology_id != item.technology_id
            or not any(
                (article.card_id, article.date)
                == (item.representative_card_id, item.briefing_date)
                and (
                    item.coverage_relation is None
                    or item.coverage_relation == article.relation
                )
                for article in detail.articles
            )
            or (
                item.summary is not None
                and (detail.summary is None or item.summary != detail.summary.text)
            )
            or item.coverage_count != len(detail.articles)
        ):
            raise ValueError(
                f"invalid_detail_ref file={ARCHIVE_PATH} id={item.item_id}"
            )
    if details.keys() != {item.detail_key for item in archive.items}:
        raise ValueError(f"unlisted_detail file={ARCHIVE_PATH}")

    for path, feed in feeds.items():
        if any(story.technology_id not in technology_ids for story in feed.stories):
            raise ValueError(f"unknown_technology_id file={path}")

    for key, detail in details.items():
        path = f"editorial/tech/{key}.json"
        article_ids = [article.card_id for article in detail.articles]
        _check_cards(cards, article_ids, path)
        if detail.summary is not None:
            _check_claims(cards, article_ids, set(detail.summary.claim_ids), path)
            if manifest.source_history_sha256 is not None and not any(
                set(detail.summary.claim_ids)
                <= {
                    claim.claim_id
                    for claim in card.claims
                    if claim.status == "supported"
                }
                and any(
                    sentence.text == detail.summary.text
                    and set(sentence.claim_ids) == set(detail.summary.claim_ids)
                    for sentence in card.what
                )
                for card_id in article_ids
                if isinstance(card := cards[card_id], ResearchCard)
            ):
                raise ValueError(f"unsupported_summary file={path}")
        for relation in detail.related:
            endpoints = {relation.source_id, relation.target_id}
            index = (
                technology_ids
                if relation.type in {"related", "alternative"}
                else cards.keys()
            )
            if relation.status != "verified" or endpoints - index:
                raise ValueError(
                    f"invalid_relation_ref file={path} id={relation.relation_id}"
                )
    return manifest
