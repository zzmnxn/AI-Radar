from pathlib import Path

from radar.prefilter import load_candidate_settings
from radar.research_select import ResearchSettings, load_research_settings, select_cards

from test_research_cards import answer, build, checked
from test_research_verify import REDDIT, claim, event, run

SETTINGS = ResearchSettings()


def item(event_id="e1", *claims, level=3, revision=1, tier="worth_trying"):
    source = event(*(claims or [claim()]), event_id=event_id)
    source.members[0].finding.importance.level = level
    result = run([source.model_copy(update={"revision": revision})])[0]
    return result, build(result, answer(tier=tier))


def both_agents(event_id):
    source = event(claim(), event_id=event_id)
    other = source.members[0].model_copy(
        update={"agent": "chatgpt_scheduled", "entry_key": "f:2"}
    )
    result = run([source.model_copy(update={"members": [*source.members, other]})])[0]
    return result, build(result, answer())


def ids(cards):
    return [c.event_id for c in cards]


def test_score_and_agreement_order():
    # level 3 = 45, official +10; agreement +15
    cards = select_cards([item("solo"), both_agents("both")], [], SETTINGS)
    assert ids(cards) == ["both", "solo"]
    assert [c.score for c in cards] == [70, 55]


def test_threshold_boundary():
    at = SETTINGS.model_copy(update={"min_score": 55})
    above = SETTINGS.model_copy(update={"min_score": 56})
    assert ids(select_cards([item()], [], at)) == ["e1"]
    assert select_cards([item()], [], above) == []


def test_shown_revision_is_blocked_and_higher_revision_is_an_update():
    shown = [
        {"event_id": "e1", "revision": 1, "card_id": "card_old", "date": "2026-11-26"}
    ]
    assert select_cards([item()], shown, SETTINGS) == []
    (card,) = select_cards([item(revision=2)], shown, SETTINGS)
    assert card.update_of == "card_old"


def test_tier_is_corrected_by_score_and_grouped():
    cards = select_cards(
        [
            item("low", level=2, tier="must_know"),
            item("mid", level=3, tier="must_know"),
            item("high", level=5, tier="must_know"),
        ],
        [],
        SETTINGS,
    )
    assert [(c.event_id, c.tier) for c in cards] == [
        ("high", "must_know"),
        ("mid", "worth_trying"),
        ("low", "worth_watching"),
    ]


def test_no_card_cap_and_community_stays_watch():
    items = [item(f"e{i}", level=5) for i in range(8)]
    community = item("reddit", claim(url=REDDIT), level=1)
    cards = select_cards([*items, community], [], SETTINGS)
    assert len(cards) == 9
    assert (cards[-1].event_id, cards[-1].tier) == ("reddit", "worth_watching")


def test_rejected_events_have_no_card():
    result = checked(claim(quote=None))
    assert select_cards([(result, None)], [], SETTINGS) == []


def test_settings_load_from_the_shared_pipeline_file():
    config = Path(__file__).parent.parent / "config"
    assert load_research_settings(config).max_fetches == 200
    assert load_candidate_settings(config).pipeline.research
