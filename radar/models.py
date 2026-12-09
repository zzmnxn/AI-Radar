import json
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    RootModel,
    model_validator,
)

from .config import DEADLINE_KST, SCHEMA_VERSION

SourceClass = Literal["official", "community", "research", "product", "aggregator"]
Availability = Literal[
    "available", "beta", "preview", "research", "announced", "unknown"
]
AccessType = Literal[
    "open",
    "signup",
    "waitlist",
    "paid",
    "enterprise",
    "region_limited",
    "api_only",
    "unknown",
]
ClaimRole = Literal["what", "why", "how", "availability", "access"]
Pool = Literal["interest", "explore", "impact"]
Count = Annotated[int, Field(ge=0)]
Revision = Annotated[int, Field(ge=1)]
Rating = Annotated[int, Field(ge=0, le=5, description="정수 0~5")]
# Interest categories, then security news
# (not an interest to rank by) and the fallback.
CATEGORIES = (
    "AI 코딩 도구",
    "에이전트 확장",
    "MCP·도구 연결",
    "에이전트 설계·스택",
    "컨텍스트·메모리",
    "GenUI·AI 인터페이스",
    "AI 개발 워크플로",
    "새 모델·API",
    "로컬·오픈 모델",
    "새 AI 서비스",
    "에이전트 작업 환경",
    "AI 활용 패턴",
    "보안·운영",
    "기타",
)
Category = Annotated[
    Literal[CATEGORIES],
    BeforeValidator(lambda value: value if value in CATEGORIES else "기타"),
]
Rate = Annotated[float, Field(ge=0, le=1)]
Quote = Annotated[
    str,
    Field(
        min_length=1,
        max_length=200,
        description="원문에서 그대로 복사한 연속 구간, 20~200자",
    ),
]
Sentence = Annotated[
    str, Field(min_length=1, description="한국어 한 문장, 약 60자 이내")
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceMetrics(Contract):
    hn_points: Count | None = None


class RawMetrics(SourceMetrics):
    gh_stars: Count | None = None


class ItemMetadata(Contract):
    item_id: str
    source_id: str
    source_class: SourceClass
    url: HttpUrl
    canonical_url: HttpUrl
    link_target_url: HttpUrl | None = None
    title: str
    published_at: AwareDatetime | None = None
    source_updated_at: AwareDatetime | None = None
    first_seen_at: AwareDatetime


class RawItem(ItemMetadata):
    snippet: str = Field(default="", max_length=300)
    source_tags: list[str] = Field(default_factory=list)
    metrics: RawMetrics = Field(default_factory=RawMetrics)


class SourceRef(ItemMetadata):
    org: str
    snippet_sha256: str
    source_tags: list[str] = Field(default_factory=list)
    metrics: SourceMetrics = Field(default_factory=SourceMetrics)


class EventMember(Contract):
    ref: SourceRef
    role: Literal["primary", "official", "coverage", "discussion"]
    merge_reason: str


class EventRevision(Contract):
    revision: Revision
    revised_at: AwareDatetime
    reason: str


class EventRecord(Contract):
    event_id: str
    revision: Revision
    fingerprint: str
    primary_item_id: str
    title: str
    members: list[EventMember] = Field(min_length=1)
    related_event_ids: list[str] = Field(default_factory=list)
    rule_tags: list[str] = Field(default_factory=list)
    # New technical concepts named by the daily LLM extraction (lowercase).
    concept_tags: list[str] = Field(default_factory=list)
    taxonomy_version: str
    first_seen_at: AwareDatetime
    revision_history: list[EventRevision] = Field(min_length=1)
    last_activity_at: AwareDatetime
    analysis_status: Literal["none", "queued", "deferred", "done", "failed", "expired"]


class EvidenceMeta(Contract):
    url: HttpUrl
    final_url: HttpUrl
    http_status: Annotated[int, Field(ge=100, le=599)]
    content_type: str
    fetched_at: AwareDatetime
    text_sha256: str
    chars: Count
    truncated: bool


class Scores(Contract):
    practical: Rating
    impact: Rating
    novelty: Rating
    trust: Rating
    interest: Rating


class Access(Contract):
    type: AccessType
    note_ko: str | None = None


class Claim(Contract):
    role: ClaimRole
    sentence_index: Count | None = None
    text: str
    evidence_url: HttpUrl
    evidence_quote: Quote


class EvalResult(Contract):
    scores: Scores
    # Exit for items a practitioner would not act on; defaults keep stored rows valid.
    worth_briefing: bool = True
    skip_reason: str = Field(
        default="",
        max_length=80,
        description="worth_briefing이 false일 때 한 구절 사유",
    )
    category: Category
    tags: list[str]
    title_ko: str
    what: list[Sentence] = Field(min_length=1, max_length=2)
    why: list[Sentence] = Field(min_length=1, max_length=2)
    how: list[Sentence] = Field(max_length=3)
    availability: Availability
    access: Access
    claims: list[Claim]
    uncertainty: str | None = None


class ClaimCheck(Contract):
    role: ClaimRole
    sentence_index: Count | None = None
    quote_found: bool
    numbers_match: bool
    support: Literal["supported", "partial", "unsupported", "nei", "not_checked"]


class Verification(Contract):
    link_ok: bool
    level: Literal["verified", "partial"]
    claims: list[ClaimCheck]
    quote_found_rate: Rate
    supported_rate: Rate


class Usage(Contract):
    input_tokens: Count
    output_tokens: Count


class AnalysisRecord(Contract):
    analysis_id: str
    event_id: str
    revision: Revision
    analyzer_version: str
    evidence: list[EvidenceMeta]
    eval: EvalResult
    verification: Verification
    verdict: Literal["accepted", "partial", "rejected"]
    rejection_reason: str | None = None
    usage: Usage
    created_at: AwareDatetime


class CardSource(Contract):
    source_id: str
    source_class: SourceClass
    org: str
    url: HttpUrl
    title: str


class VerificationSummary(Contract):
    level: Literal["verified", "partial"]
    claims: list[Claim]
    uncertainty: str | None = None


class Card(Contract):
    card_id: str
    event_id: str
    revision: Revision
    analysis_id: str
    update_of: str | None = None
    title_ko: str
    category: str
    tags: list[str]
    published_at: AwareDatetime | None = None
    sources: list[CardSource]
    what: list[Sentence] = Field(min_length=1)
    why: list[Sentence]
    how: list[Sentence] = Field(max_length=3)
    availability: Availability
    access: Access
    verification_summary: VerificationSummary
    score: Annotated[float, Field(ge=0, le=100)]
    pool: Pool


class BriefingCounts(Contract):
    raw: Count
    events: Count
    candidates: Count
    analyzed: Count
    accepted: Count
    selected: Count
    deferred: Count


class EmergingSource(Contract):
    event_id: str
    title: str
    org: str
    url: HttpUrl
    published_at: AwareDatetime | None = None


class EmergingItem(Contract):
    tag: str
    kind: Literal["discovery", "watch"]
    reason_ko: str
    sources: list[EmergingSource] = Field(default_factory=list)


class Briefing(Contract):
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    date: date
    run_id: str
    generated_at: AwareDatetime
    counts: BriefingCounts
    headline_ko: str
    cards: list[Card] = Field(max_length=5)
    emerging: list[EmergingItem] = Field(max_length=3)


Tier = Literal["must_know", "worth_trying", "worth_watching"]
# GenUI strings are rendered as text; markup and links are refused so they
# never look like something the reader can follow.
MARKUP = r"<[A-Za-z/!]|\]\("


def _plain(value):
    if re.search(MARKUP, value):
        raise ValueError("HTML and markdown links are not allowed")
    return value


Plain = AfterValidator(_plain)
Label = Annotated[str, Field(min_length=1, max_length=80), Plain]
Body = Annotated[str, Field(min_length=1, max_length=400), Plain]
# Code is shown verbatim, so angle brackets are legitimate there.
Code = Annotated[str, Field(min_length=1, max_length=2000)]


class StepItem(Contract):
    title: Label
    body: Body
    code: Code | None = None


class StepsBlock(Contract):
    type: Literal["steps"]
    items: list[StepItem] = Field(min_length=1, max_length=10)


class CodeBlock(Contract):
    type: Literal["code"]
    lang: Annotated[str, Field(max_length=30)]
    code: Code


class ComparisonBlock(Contract):
    type: Literal["comparison"]
    columns: list[Label] = Field(min_length=2, max_length=4)
    rows: list[list[Body]] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def rows_match_columns(self):
        if any(len(row) != len(self.columns) for row in self.rows):
            raise ValueError("Every row needs one cell per column")
        return self


class ChecklistBlock(Contract):
    type: Literal["checklist"]
    items: list[Body] = Field(min_length=1, max_length=10)


class CalloutBlock(Contract):
    type: Literal["callout"]
    tone: Literal["info", "warn", "security"]
    text: Body


class AdvisoryBlock(Contract):
    type: Literal["advisory"]
    ids: list[Label] = Field(max_length=10)
    affected: Body
    fixed: Body | None = None
    action: Body
    exploited: bool | None = None


class TimelineItem(Contract):
    date: Label
    label: Body


class TimelineBlock(Contract):
    type: Literal["timeline"]
    items: list[TimelineItem] = Field(min_length=1, max_length=10)


class FactItem(Contract):
    label: Label
    value: Body


class FactsBlock(Contract):
    type: Literal["facts"]
    items: list[FactItem] = Field(min_length=1, max_length=10)


class TextBlock(Contract):
    type: Literal["text"]
    title: Label
    body: Body


Block = Annotated[
    StepsBlock
    | CodeBlock
    | ComparisonBlock
    | ChecklistBlock
    | CalloutBlock
    | AdvisoryBlock
    | TimelineBlock
    | FactsBlock
    | TextBlock,
    Field(discriminator="type"),
]


class CitedSentence(Contract):
    text: str = Field(min_length=1)
    claim_ids: list[str] = Field(min_length=1)


class ReleaseChange(CitedSentence):
    kind: Literal["new_feature", "fix", "breaking", "security", "other"]


class CardClaim(Contract):
    claim_id: str
    text: str
    url: HttpUrl
    quote: Quote | None = None
    status: Literal["supported", "partial", "community_unverified"]


class ResearchSource(Contract):
    url: HttpUrl
    title: str


class AgentRun(Contract):
    agent: str
    slot: str


class ResearchExplanation(Contract):
    what_is: Body | None = None
    how_it_works: Body | None = None
    difference: Body | None = None
    try_it: Body | None = None
    limits: Body | None = None


class GitHubSignals(Contract):
    stars: Count
    delta_7d: int | None = None
    delta_days: Annotated[int, Field(ge=1, le=7)] | None = None
    suspect: bool = False
    suspect_reasons: list[str] = Field(default_factory=list)


class ResearchCard(Contract):
    card_id: str
    event_id: str
    revision: Revision
    update_of: str | None = None
    title_ko: str
    category: Category
    tags: list[str]
    tier: Tier
    published_at: AwareDatetime | None = None
    what: list[CitedSentence] = Field(min_length=1)
    why: list[CitedSentence]
    how: list[CitedSentence]
    detail: str | None = None
    constraints: list[str] = Field(default_factory=list)
    sources: list[ResearchSource] = Field(min_length=1)
    found_by: list[AgentRun] = Field(min_length=1)
    lane: Literal["daily", "weekly"] = "daily"
    changes: list[ReleaseChange] = Field(default_factory=list)
    digest_only: bool = False
    signals: GitHubSignals | None = None
    claims: list[CardClaim] = Field(min_length=1)
    verification: Literal["verified", "partial", "community"]
    # How well the news fits the reader's taste (0-3); None before it was judged.
    interest_fit: Annotated[int, Field(ge=0, le=3)] | None = None
    actively_exploited: bool = False
    score: Annotated[float, Field(ge=0, le=100)]
    blocks: list[Block] = Field(default_factory=list, max_length=4)
    # Components built from the agents' notes; shown as unchecked.
    detail_blocks: list[Block] = Field(default_factory=list, max_length=6)
    explanation: ResearchExplanation | None = None

    @model_validator(mode="after")
    def sentences_cite_known_claims(self):
        known = {claim.claim_id for claim in self.claims}
        for sentence in (*self.what, *self.why, *self.how, *self.changes):
            if not known.issuperset(sentence.claim_ids):
                raise ValueError("A sentence cites an unknown claim")
        return self


class Coverage(Contract):
    runs_expected: Count
    runs_seen: Count
    missing: list[AgentRun]
    incomplete: list[AgentRun]
    rejected_rows: Count


class BriefingV2(Contract):
    """Research pipeline briefing: tiers instead of a fixed card count."""

    schema_version: Literal[2]
    date: date
    run_id: str
    generated_at: AwareDatetime
    headline_ko: str
    cards: list[ResearchCard]
    emerging: list[EmergingItem] = Field(max_length=3)
    coverage: Coverage


def load_briefing(data: str | bytes) -> Briefing | BriefingV2:
    """Published files are immutable, so both versions stay readable."""
    version = json.loads(data).get("schema_version")
    return (BriefingV2 if version == 2 else Briefing).model_validate_json(data)


class IndexEntry(Contract):
    path: str
    headline_ko: str
    card_count: Count
    categories: list[str]
    tags: list[str]
    titles: list[str] = Field(default_factory=list)


class YearIndex(RootModel[dict[str, IndexEntry]]):
    pass


class PublishedSnapshot(Contract):
    date: date
    run_id: str
    generated_at: AwareDatetime
    files: dict[str, Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]]


class SourceCounts(Contract):
    active: Count
    complete: Count
    partial: Count
    failed: Count


class PromptDrift(Contract):
    agent: str
    slot: Literal["A", "B", "C"]
    seen: list[str | None]
    expected: str


class LastRun(Contract):
    run_id: str
    date: date
    started_at: AwareDatetime
    finished_at: AwareDatetime
    outcome: Literal["ok", "failed", "skipped"]
    failed_stage: str | None = None
    message: str | None = None
    sources: SourceCounts
    prompt_drift: list[PromptDrift] = Field(default_factory=list)


class Manifest(Contract):
    schema_version: Literal[SCHEMA_VERSION] = SCHEMA_VERSION
    deadline_kst: Literal[DEADLINE_KST] = DEADLINE_KST
    published: PublishedSnapshot | None = None
    last_success_at: AwareDatetime | None = None
    last_run: LastRun
