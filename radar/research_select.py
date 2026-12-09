"""Score research cards and sort them into tiers. There is no card count limit."""

from pathlib import Path

import yaml
from pydantic import Field

from .models import Contract

TIERS = ("must_know", "worth_trying", "worth_watching")
SECURITY = "보안·운영"


class ResearchSettings(Contract):
    # Taste fit (0-3) leads the score; the agents' importance only refines it.
    fit_weight: float = 20
    importance_weight: float = 8
    agreement_bonus: float = 10
    official_bonus: float = 5
    partial_penalty: float = 10
    # Cards below this score are dropped; community and exploited cards are exempt.
    min_score: float = Field(default=40, ge=0, le=100)
    # A direct-fit card needs this score to be must_know.
    must_know_score: float = Field(default=75, ge=0, le=100)
    allow_partial_why: bool = True
    max_fetches: int = Field(default=200, ge=1)
    # Credibility gate: a listed source, or this much outside reaction.
    min_stars: int = Field(default=100, ge=0)
    min_hn_points: int = Field(default=50, ge=0)
    official_sites: list[str] = Field(default_factory=list)
    official_github_owners: list[str] = Field(default_factory=list)
    trusted_sites: list[str] = Field(default_factory=list)
    # Rejected unless Hacker News reacted: anyone can post, or it only reprints.
    personal_sites: list[str] = Field(default_factory=list)
    reprint_sites: list[str] = Field(default_factory=list)


def load_research_settings(directory: Path) -> ResearchSettings:
    document = yaml.safe_load((directory / "pipeline.yaml").read_text(encoding="utf-8"))
    return ResearchSettings.model_validate(document.get("research", {}))


def _fit(card):
    return 2 if card.interest_fit is None else card.interest_fit


def _score(checked, card, settings):
    members = checked.event.members
    supported = {v.claim_ref for v in checked.verdicts if v.status == "supported"}
    official = any(
        m.finding.agent_claimed_status == "official_confirmed"
        and any(ref.startswith(f"{m.entry_key}#") for ref in supported)
        for m in members
    )
    score = _fit(card) * settings.fit_weight
    score += max(m.finding.importance.level for m in members) * (
        settings.importance_weight
    )
    score += settings.agreement_bonus * (len(checked.event.agents) > 1)
    score += settings.official_bonus * official
    score -= settings.partial_penalty * (checked.verification == "partial")
    return min(100, max(0, score))


def _tier(card, score, settings):
    fit = _fit(card)
    if card.verification == "community":
        return "worth_watching"
    if card.category == SECURITY:
        # The reader's own tools, or confirmed exploitation; nothing else.
        return "must_know" if card.actively_exploited or fit == 3 else "worth_watching"
    if fit <= 1 or card.tier == "worth_watching":
        return "worth_watching"
    if card.tier == "must_know" and fit == 3 and score >= settings.must_know_score:
        return "must_know"
    return "worth_trying"


def select_cards(items, shown, settings: ResearchSettings, capped=frozenset()):
    """`items` are (CheckedEvent, card or None); `shown` are recent shown rows.

    `capped` event ids rest on unlisted sources only and stay worth_watching.
    """
    seen = {(row["event_id"], row["revision"]) for row in shown}
    previous = {}
    for row in sorted(shown, key=lambda row: (row["revision"], row["date"])):
        previous[row["event_id"]] = row
    best = {}
    for checked, card in items:
        if card is None or (card.event_id, card.revision) in seen:
            continue
        score = _score(checked, card, settings)
        exempt = card.verification == "community" or card.actively_exploited
        if not exempt and score < settings.min_score:
            continue
        prior = previous.get(card.event_id)
        if prior and prior["revision"] > card.revision:
            continue
        card = card.model_copy(
            update={
                "score": score,
                "tier": "worth_watching"
                if card.event_id in capped
                else _tier(card, score, settings),
                "update_of": prior["card_id"] if prior else None,
            }
        )
        current = best.get(card.event_id)
        if current is None or card.revision > current.revision:
            best[card.event_id] = card
    return sorted(
        best.values(), key=lambda c: (TIERS.index(c.tier), -c.score, c.event_id)
    )
