"""Read one night of scheduled web research from the landing table.

Rows are written by external agents: every field is untrusted data. The
completion marker is not trusted either (it has been recorded before the
findings), so whatever finding rows exist at read time are used.
"""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    Field,
    HttpUrl,
    ValidationError,
    model_validator,
)

from .models import GitHubSignals, ResearchExplanation

SCHEDULED_AGENTS = ("chatgpt_scheduled", "claude_scheduled")
CODE_DISCOVER = "code_discover"
AGENTS = (*SCHEDULED_AGENTS, CODE_DISCOVER)
SLOTS = ("A", "B", "C")
COLUMNS = (
    "run_id",
    "entry_key",
    "agent",
    "slot",
    "entry_type",
    "payload",
    "received_at",
)
QUOTE_LIMIT = 200

Text = Annotated[str, Field(min_length=1)]
List_ = BeforeValidator(lambda value: [] if value is None else value)
Strings = Annotated[list[str], List_]


class FindingClaim(BaseModel):
    field: Literal["what", "why", "how", "constraint"]
    claim: Text
    url: HttpUrl
    quote: str | None = None
    quote_truncated: bool = False
    location: str | None = None
    agent_judgment: str | None = None

    @model_validator(mode="after")
    def cut_quote(self):
        if self.quote and len(self.quote) > QUOTE_LIMIT:
            self.quote, self.quote_truncated = self.quote[:QUOTE_LIMIT], True
        return self


class Importance(BaseModel):
    level: Annotated[int, Field(ge=1, le=5)]
    reason: str | None = None


class ResearchFinding(BaseModel):
    schema_version: Literal["radar-landing-v1"]
    title: Text
    original_url: HttpUrl
    what: Text
    why: Text
    claims: list[FindingClaim] = Field(min_length=1)
    importance: Importance
    value_axes: list[Literal["must_know", "worth_trying", "worth_watching"]] = Field(
        min_length=1
    )
    agent_claimed_status: Literal[
        "official_confirmed", "public_implementation", "community_claim", "unverified"
    ]
    topic_key: str | None = None
    how: str | None = None
    detailed_explanation: ResearchExplanation | str | None = None
    technical_details: str | None = None
    published_at: str | None = None
    model_id: str | None = None
    prompt_version: str | None = None
    constraints: Strings = Field(default_factory=list)
    use_cases: Strings = Field(default_factory=list)
    proposed_categories: Strings = Field(default_factory=list)
    tags: Strings = Field(default_factory=list)
    sources: Annotated[list[dict], List_] = Field(default_factory=list)
    security: dict | None = None
    signals: GitHubSignals | None = None
    lane_hint: Literal["weekly"] | None = None


class BatchFinding(BaseModel):
    entry_key: str
    agent: str
    slot: str
    received_at: datetime
    finding: ResearchFinding


class RejectedRow(BaseModel):
    entry_key: str
    reason: str


class RunStatus(BaseModel):
    agent: str
    slot: str
    started: bool = False
    completed: bool = False
    claimed_count: int | None = None
    actual_count: int = 0
    late_rows: int = 0
    errors: list[str] = Field(default_factory=list)

    @property
    def missing(self):
        return not (self.started or self.completed or self.actual_count)

    @property
    def incomplete(self):
        return not self.missing and not self.completed


class ResearchBatch(BaseModel):
    batch_date: date
    findings: list[BatchFinding]
    runs: list[RunStatus]
    rejected: list[RejectedRow]
    warnings: list[str]


def _reason(error):
    # Field paths and error types only; row values stay out of logs.
    return "; ".join(
        f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in error.errors()[:5]
    )


def parse_batch(rows, batch_date):
    runs = {(a, s): RunStatus(agent=a, slot=s) for a in SCHEDULED_AGENTS for s in SLOTS}
    findings, rejected, warnings, completed_at = [], [], [], {}
    rows = sorted(rows, key=lambda r: r["received_at"])
    for row in rows:
        key = (row["agent"], row["slot"])
        if key not in runs:
            rejected.append(
                RejectedRow(entry_key=row["entry_key"], reason="unknown agent or slot")
            )
            continue
        status = runs[key]
        payload = row["payload"] if isinstance(row["payload"], dict) else {}
        if row["entry_type"] == "run_started":
            status.started = True
        elif row["entry_type"] == "run_completed":
            status.completed = True
            completed_at[key] = row["received_at"]
            count = payload.get("finding_count")
            status.claimed_count = count if isinstance(count, int) else None
            errors = payload.get("errors")
            status.errors = [str(e) for e in errors] if isinstance(errors, list) else []
        elif row["entry_type"] == "finding":
            status.actual_count += 1
            if key in completed_at and row["received_at"] > completed_at[key]:
                status.late_rows += 1
            try:
                # Discovery signals are measured locally. Scheduled rows cannot supply them.
                value = row["payload"]
                if isinstance(value, dict):
                    value = {
                        key: item
                        for key, item in value.items()
                        if key not in {"signals", "lane_hint"}
                    }
                finding = ResearchFinding.model_validate(value)
            except ValidationError as error:
                rejected.append(
                    RejectedRow(entry_key=row["entry_key"], reason=_reason(error))
                )
                continue
            findings.append(
                BatchFinding(
                    entry_key=row["entry_key"],
                    agent=row["agent"],
                    slot=row["slot"],
                    received_at=row["received_at"],
                    finding=finding,
                )
            )
    for status in runs.values():
        name = f"{status.agent}:{status.slot}"
        if status.completed and status.claimed_count != status.actual_count:
            warnings.append(
                f"{name} claimed {status.claimed_count}, found {status.actual_count}"
            )
        if status.late_rows:
            warnings.append(f"{name} {status.late_rows} rows after completion")
    return ResearchBatch(
        batch_date=batch_date,
        findings=findings,
        runs=list(runs.values()),
        rejected=rejected,
        warnings=warnings,
    )


def load_batch(db, batch_date):
    """Runs of publish date D write batch D-1; the caller passes the batch date."""
    result = db.execute(
        f"SELECT {', '.join(COLUMNS)} FROM public.radar_research_landing"
        " WHERE split_part(run_id, ':', 2) = %s",
        (batch_date.isoformat(),),
    )
    return parse_batch(
        [dict(zip(COLUMNS, row)) for row in result.fetchall()], batch_date
    )
