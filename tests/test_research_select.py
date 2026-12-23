from pathlib import Path

from radar.research_select import ResearchSettings, load_research_settings, select_cards

from test_research_cards import answer, build, checked
from test_research_verify import REDDIT, claim, event, run

SETTINGS = ResearchSettings()


def item(
    event_id="e1",
    *claims,
    level=3,
    revision=1,
    tier="worth_trying",
    **answered,
):
    source = event(*(claims or [claim()]), event_id=event_id)
    source.members[0].finding.importance.level = level
    result = run([source.model_copy(update={"revision": revision})])[0]
    return result, build(result, answer(tier=tier, **answered))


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
    # fit 2 = 40, level 3 = 24, official +5; agreement +10
    cards = select_cards([item("solo"), both_agents("both")], [], SETTINGS)
    assert ids(cards) == ["both", "solo"]
    assert [c.score for c in cards] == [79, 69]


def test_no_min_score_drop(tmp_path):
    (tmp_path / "pipeline.yaml").write_text("research: {min_score: 100}")
    settings = load_research_settings(tmp_path)
    assert ids(select_cards([item()], [], settings)) == ["e1"]


def test_shown_revision_is_blocked_and_higher_revision_is_an_update():
    shown = [
        {"event_id": "e1", "revision": 1, "card_id": "card_old", "date": "2026-11-26"}
    ]
    assert select_cards([item()], shown, SETTINGS) == []
    (card,) = select_cards([item(revision=2)], shown, SETTINGS)
    assert card.update_of == "card_old"


def tiers(*items):
    return {c.event_id: c.tier for c in select_cards(list(items), [], SETTINGS)}


def test_must_know_needs_a_direct_taste_fit():
    assert tiers(
        item("direct", interest_fit=3, level=4, tier="must_know"),
        item("related", interest_fit=2, level=5, tier="must_know"),
        item("general", interest_fit=1, level=5, tier="must_know"),
        item("weak", interest_fit=3, level=1, tier="must_know"),
        item("early", interest_fit=3, level=5, tier="worth_watching"),
    ) == {
        "direct": "must_know",
        "related": "worth_trying",
        "general": "worth_watching",
        "weak": "worth_trying",
        "early": "worth_watching",
    }


def test_security_is_must_know_for_my_tools_or_real_exploitation():
    security = dict(category="보안·운영", tier="worth_trying")
    assert tiers(
        item(
            "mine",
            claim(text="Codex 취약점"),
            interest_fit=3,
            affected_tool="Codex",
            **security,
        ),
        item("exploited", interest_fit=0, level=1, actively_exploited=True, **security),
        item("other", interest_fit=2, level=5, **security),
    ) == {"mine": "must_know", "exploited": "must_know", "other": "worth_watching"}


def test_off_interest_news_stays_worth_watching():
    assert tiers(item("off", interest_fit=0, level=3)) == {"off": "worth_watching"}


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


def test_must_know_also_needs_the_synthesizer_to_say_so():
    assert tiers(item("e", interest_fit=3, level=5, tier="worth_trying")) == {
        "e": "worth_trying"
    }


def test_unlisted_events_stay_on_the_watch_list():
    cards = select_cards(
        [item("e", interest_fit=3, level=5, tier="must_know")],
        [],
        SETTINGS,
        capped={"e"},
    )
    assert [c.tier for c in cards] == ["worth_watching"]
