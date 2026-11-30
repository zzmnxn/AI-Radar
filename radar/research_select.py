"""Score research cards and sort them into tiers. There is no card count limit."""

from pathlib import Path

import yaml
from pydantic import Field

from .models import Contract

TIERS = ("must_know", "worth_trying", "worth_watching")


class ResearchSettings(Contract):
    importance_weight: float = 15
    agreement_bonus: float = 15
    official_bonus: float = 10
    partial_penalty: float = 10
    # Cards below this score are dropped; community cards are exempt.
    min_score: float = Field(default=40, ge=0, le=100)
    # A must_know card below this score becomes worth_trying.
    must_know_score: float = Field(default=70, ge=0, le=100)
    # Any card below this score becomes worth_watching.
    worth_trying_score: float = Field(default=50, ge=0, le=100)
    allow_partial_why: bool = True
    max_fetches: int = Field(default=200, ge=1)


def load_research_settings(directory: Path) -> ResearchSettings:
    document = yaml.safe_load((directory / "pipeline.yaml").read_text(encoding="utf-8"))
    return ResearchSettings.model_validate(document.get("research", {}))


def _score(checked, settings):
    members = checked.event.members
    supported = {v.claim_ref for v in checked.verdicts if v.status == "supported"}
    official = any(
        m.finding.agent_claimed_status == "official_confirmed"
        and any(ref.startswith(f"{m.entry_key}#") for ref in supported)
        for m in members
    )
    score = max(m.finding.importance.level for m in members) * (
        settings.importance_weight
    )
    score += settings.agreement_bonus * (len(checked.event.agents) > 1)
    score += settings.official_bonus * official
    score -= settings.partial_penalty * (checked.verification == "partial")
    return min(100, max(0, score))


def _tier(card, score, settings):
    if card.verification == "community" or score < settings.worth_trying_score:
        return "worth_watching"
    if card.tier == "must_know" and score < settings.must_know_score:
        return "worth_trying"
    return card.tier


def select_cards(items, shown, settings: ResearchSettings):
    """`items` are (CheckedEvent, card or None); `shown` are recent shown rows."""
    seen = {(row["event_id"], row["revision"]) for row in shown}
    previous = {}
    for row in sorted(shown, key=lambda row: (row["revision"], row["date"])):
        previous[row["event_id"]] = row
    best = {}
    for checked, card in items:
        if card is None or (card.event_id, card.revision) in seen:
            continue
        score = _score(checked, settings)
        if card.verification != "community" and score < settings.min_score:
            continue
        prior = previous.get(card.event_id)
        if prior and prior["revision"] > card.revision:
            continue
        card = card.model_copy(
            update={
                "score": score,
                "tier": _tier(card, score, settings),
                "update_of": prior["card_id"] if prior else None,
            }
        )
        current = best.get(card.event_id)
        if current is None or card.revision > current.revision:
            best[card.event_id] = card
    return sorted(
        best.values(), key=lambda c: (TIERS.index(c.tier), -c.score, c.event_id)
    )
