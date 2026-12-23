"""Build a card from verified claims only; unsupported sentences are removed."""

from datetime import datetime
from hashlib import sha256
from typing import Literal

from pydantic import Field

from .models import (
    AgentRun,
    Block,
    CardClaim,
    Category,
    CitedSentence,
    Contract,
    ReleaseChange,
    ResearchCard,
    ResearchExplanation,
    ResearchSource,
    Tier,
)
from .research_select import SECURITY
from .research_verify import CheckedEvent, claim_refs

SOURCE_TEXT_CHARS = 1500
CHANGE_PRIORITY = {"security": 0, "breaking": 1, "new_feature": 2, "fix": 3, "other": 3}


class SynthCard(Contract):
    title_ko: str = Field(min_length=1, max_length=80)
    category: Category
    tags: list[str]
    tier: Tier
    what: list[CitedSentence]
    why: list[CitedSentence]
    how: list[CitedSentence]
    detail: str | None
    explanation: ResearchExplanation | None = None
    constraints: list[str]
    blocks: list[Block] = Field(max_length=4)
    detail_blocks: list[Block] = Field(max_length=6)
    interest_fit: int = Field(ge=0, le=3)
    # The reader's tool a security story hits; naming it is what earns fit 3.
    affected_tool: (
        Literal["Claude", "Claude Code", "Codex", "ChatGPT", "MCP", "GitHub", "Notion"]
        | None
    ) = None
    actively_exploited: bool
    change_kind: Literal["deprecation", "breaking", "new_feature"] | None = None
    changes: list[ReleaseChange] = Field(default_factory=list)


def _usable(checked):
    """claim_ref -> (claim, status) for the claims a card may cite at all."""
    allowed = {"supported", "partial"}
    if checked.verification == "community":
        allowed.add("community_unverified")
    statuses = {v.claim_ref: v.status for v in checked.verdicts}
    return {
        ref: (claim, statuses[ref])
        for ref, claim in claim_refs(checked.event)
        if statuses[ref] in allowed
    }


def _explanation_note(explanation):
    if isinstance(explanation, ResearchExplanation):
        return explanation.model_dump(exclude_none=True)
    return (explanation or "")[:SOURCE_TEXT_CHARS]


def _payload(checked, usable):
    # The model leads with what it reads first, so the biggest news goes first.
    members = sorted(checked.event.members, key=lambda m: -m.finding.importance.level)
    order = {m.entry_key: index for index, m in enumerate(members)}
    claims = sorted(usable.items(), key=lambda item: order[item[0].rsplit("#", 1)[0]])
    return {
        "community": checked.verification == "community",
        "members": [
            {
                "agent": m.agent,
                **{
                    name: (getattr(m.finding, name) or "")[:SOURCE_TEXT_CHARS]
                    for name in (
                        "title",
                        "what",
                        "why",
                        "how",
                        "technical_details",
                    )
                },
                "detailed_explanation": _explanation_note(
                    m.finding.detailed_explanation
                ),
                "source_summaries": [
                    summary[:SOURCE_TEXT_CHARS]
                    for source in m.finding.sources[:10]
                    if isinstance(summary := source.get("summary_ko"), str)
                    and summary.strip()
                ],
                "constraints": m.finding.constraints[:10],
                "proposed_categories": m.finding.proposed_categories[:5],
            }
            for m in members
        ],
        "claims": [
            {
                "id": ref,
                "field": claim.field,
                "status": status,
                "claim": claim.claim,
                "quote": claim.quote,
            }
            for ref, (claim, status) in claims
        ],
    }


def _keep(sentences, usable, statuses):
    return [
        s
        for s in sentences
        if all(ref in usable and usable[ref][1] in statuses for ref in s.claim_ids)
    ]


def _blocks(blocks, grounded_how):
    """Commands are shown only when a supported how claim backs the card."""
    if grounded_how:
        return blocks
    kept = []
    for block in blocks:
        if block.type == "code":
            continue
        if block.type == "steps":
            items = [item.model_copy(update={"code": None}) for item in block.items]
            block = block.model_copy(update={"items": items})
        kept.append(block)
    return kept


def _published_at(members):
    dates = []
    for member in members:
        try:
            value = datetime.fromisoformat(member.finding.published_at or "")
        except ValueError:
            continue
        if value.tzinfo:
            dates.append(value)
    return min(dates, default=None)


def _sources(event, claims):
    titles = {}
    for member in event.members:
        for source in member.finding.sources:
            titles.setdefault(source.get("url"), source.get("title"))
        titles.setdefault(str(member.finding.original_url), member.finding.title)
    urls = dict.fromkeys(str(c.url) for c in claims)
    return [ResearchSource(url=u, title=str(titles.get(u) or u)) for u in urls]


def _lane(answer, members, community, kinds):
    if answer.category == SECURITY or kinds & {"security", "breaking"}:
        return "daily"
    if not community and (
        answer.change_kind in {"deprecation", "breaking"}
        or (
            ("new_feature" in kinds or answer.change_kind == "new_feature")
            and answer.interest_fit == 3
        )
    ):
        return "daily"
    slots = {member.slot for member in members}
    return "weekly" if slots and slots <= {"B", "C", "D"} else "daily"


def _interest_fit(answer, claims):
    """A security story fits only through a tool its own evidence names."""
    if answer.category != SECURITY:
        return answer.interest_fit
    tool = (answer.affected_tool or "").casefold()
    evidence = " ".join(f"{claim.text} {claim.quote}" for claim in claims).casefold()
    return (
        answer.interest_fit
        if tool and tool in evidence
        else min(answer.interest_fit, 2)
    )


def build_card(checked: CheckedEvent, synthesize, *, allow_partial_why):
    """Return a card, or None when synthesis fails or no what sentence survives."""
    if checked.rejection:
        return None
    usable = _usable(checked)
    answer = synthesize(_payload(checked, usable))
    if answer is None:
        return None
    community = checked.verification == "community"
    strict = {"community_unverified"} if community else {"supported"}
    what = _keep(answer.what, usable, strict)
    if not what:
        return None
    why = _keep(
        answer.why, usable, strict | ({"partial"} if allow_partial_why else set())
    )
    how = _keep(answer.how, usable, strict)
    changes = sorted(
        _keep(answer.changes, usable, {"supported"}),
        key=lambda change: CHANGE_PRIORITY[change.kind],
    )
    kinds = {change.kind for change in changes}
    # Security fixes and deprecations stay daily even when listed as plain fixes.
    digest_only = (
        bool(kinds)
        and kinds <= {"fix", "other"}
        and answer.category != SECURITY
        and not answer.actively_exploited
        and answer.change_kind not in {"deprecation", "breaking"}
    )
    cited = dict.fromkeys(
        ref for s in (*what, *why, *how, *changes) for ref in s.claim_ids
    )
    claims = [
        CardClaim(
            claim_id=ref,
            text=usable[ref][0].claim,
            url=usable[ref][0].url,
            quote=usable[ref][0].quote,
            status=usable[ref][1],
        )
        for ref in cited
    ]
    event = checked.event
    found_by = dict.fromkeys((m.agent, m.slot) for m in event.members)
    card_id = sha256(f"{event.event_id}:{event.revision}".encode()).hexdigest()[:16]
    return ResearchCard(
        card_id=f"card_{card_id}",
        event_id=event.event_id,
        revision=event.revision,
        title_ko=changes[0].text if changes else answer.title_ko,
        category=answer.category,
        tags=answer.tags,
        tier="worth_watching" if community else answer.tier,
        published_at=_published_at(event.members),
        what=what,
        why=why,
        how=how,
        detail=answer.detail,
        explanation=answer.explanation,
        constraints=answer.constraints,
        sources=_sources(event, claims),
        found_by=[AgentRun(agent=a, slot=s) for a, s in found_by],
        lane="weekly"
        if digest_only
        else _lane(answer, event.members, community, kinds),
        changes=changes,
        digest_only=digest_only,
        signals=next(
            (m.finding.signals for m in event.members if m.finding.signals), None
        ),
        claims=claims,
        verification=checked.verification,
        interest_fit=_interest_fit(answer, claims),
        # Exploitation is only believed when the sources could be checked.
        actively_exploited=answer.actively_exploited and not community,
        score=0,
        blocks=_blocks(answer.blocks, bool(how) and not community),
        detail_blocks=_blocks(answer.detail_blocks, grounded_how=False),
    )
