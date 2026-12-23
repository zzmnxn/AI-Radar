from datetime import datetime, timezone

from radar.enrich import SourceDoc
from radar.http import FetchError
from radar.models import EvidenceMeta
from radar.research import BatchFinding
from radar.research_events import ResearchEvent
from radar.research_verify import verify_events

NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)
URL = "https://example.org/post"
QUOTE = "Scheduled tasks now run for up to 30 days."
REDDIT = "https://www.reddit.com/r/x/comments/1"


def claim(field="what", url=URL, quote=QUOTE, text="최대 30일 실행된다."):
    return {"field": field, "claim": text, "url": url, "quote": quote}


def event(*claims, event_id="e1"):
    finding = {
        "schema_version": "radar-landing-v1",
        "title": "t",
        "original_url": URL,
        "what": "w",
        "why": "y",
        "claims": list(claims),
        "importance": {"level": 3},
        "value_axes": ["worth_trying"],
        "agent_claimed_status": "official_confirmed",
    }
    member = BatchFinding(
        entry_key="f:1",
        agent="claude_scheduled",
        slot="A",
        received_at=NOW,
        finding=finding,
    )
    return ResearchEvent(event_id=event_id, revision=1, members=[member])


class Fetch:
    def __init__(self, text=QUOTE, error=None):
        self.text, self.error, self.calls = text, error, []

    def __call__(self, item, *, now):
        self.calls.append(str(item.url))
        if self.error:
            raise self.error
        return SourceDoc(
            self.text,
            EvidenceMeta(
                url=item.url,
                final_url=item.url,
                http_status=200,
                content_type="text/plain",
                fetched_at=now,
                text_sha256="0" * 64,
                chars=len(self.text),
                truncated=False,
            ),
        )


def supported(rows):
    return ["supported"] * len(rows)


def run(events, fetch=None, judge=supported, max_fetches=10):
    return verify_events(
        events, judge, now=NOW, fetch=fetch or Fetch(), max_fetches=max_fetches
    )


def statuses(result):
    return [v.status for v in result.verdicts]


def test_supported_claim_verifies_the_event():
    (result,) = run([event(claim())])
    assert statuses(result) == ["supported"]
    assert result.verification == "verified" and result.rejection is None
    assert result.verdicts[0].claim_ref == "f:1#0"
    assert result.evidence[0].chars == len(QUOTE)


def test_missing_quote_and_mismatch_are_unsupported():
    (result,) = run(
        [event(claim(quote=None), claim(quote="This sentence is not in the page."))]
    )
    assert statuses(result) == ["unsupported", "unsupported"]
    assert result.verification is None and result.rejection == "what_unsupported"


def test_dead_link_is_unfetched():
    (result,) = run([event(claim())], Fetch(error=FetchError("http_error", 404)))
    assert statuses(result) == ["unfetched"] and result.rejection


def test_number_mismatch_is_partial():
    (result,) = run([event(claim(), claim(field="why", text="최대 90일 실행된다."))])
    assert statuses(result) == ["supported", "partial"]
    assert result.verification == "partial"


def test_judge_decides_and_its_failure_rejects():
    (result,) = run([event(claim())], judge=lambda rows: ["unsupported"])
    assert result.rejection == "what_unsupported"
    (result,) = run([event(claim())], judge=lambda rows: None)
    assert result.rejection == "judge_failed"


def test_each_url_is_fetched_once_within_the_cap():
    fetch = Fetch()
    results = run(
        [
            event(claim(), claim()),
            event(claim(), event_id="e2"),
            event(claim(url="https://example.org/other"), event_id="e3"),
        ],
        fetch,
        max_fetches=1,
    )
    assert fetch.calls == [URL]
    assert statuses(results[2]) == ["unfetched"]


def test_reddit_is_never_fetched():
    fetch = Fetch()
    (result,) = run([event(claim(url=REDDIT), claim(url="https://redd.it/abc"))], fetch)
    assert fetch.calls == []
    assert statuses(result) == ["community_unverified"] * 2
    assert result.verification == "community" and result.rejection is None


def test_reddit_does_not_rescue_a_failed_official_claim():
    (result,) = run([event(claim(url=REDDIT), claim(quote=None))])
    assert result.rejection == "what_unsupported"


def test_lookalike_host_is_not_reddit():
    fetch = Fetch()
    run([event(claim(url="https://notreddit.com/x"))], fetch)
    assert fetch.calls == ["https://notreddit.com/x"]


def test_a_wrong_number_of_verdicts_is_asked_again_in_halves():
    sizes = []

    def judge(rows):
        sizes.append(len(rows))
        # The model skips one verdict whenever it gets more than two rows.
        return ["supported"] * (len(rows) if len(rows) <= 2 else len(rows) - 1)

    (result,) = run([event(*[claim() for _ in range(7)])], judge=judge)
    assert statuses(result) == ["supported"] * 7
    assert result.rejection is None and result.verification == "verified"
    assert sizes == [7, 3, 1, 2, 4, 2, 2]


def test_one_unjudgeable_claim_does_not_drop_the_event():
    def judge(rows):
        return (
            []
            if any(row["claim"] == "이상한 주장" for row in rows)
            else supported(rows)
        )

    (result,) = run([event(claim(), claim(text="이상한 주장"))], judge=judge)
    assert statuses(result) == ["supported", "nei"]
    assert result.rejection is None and result.verification == "partial"


def test_a_failed_call_is_retried_once_and_not_split():
    calls = []
    (result,) = run(
        [event(*[claim() for _ in range(7)])], judge=lambda rows: calls.append(rows)
    )
    assert len(calls) == 2 and result.rejection == "judge_failed"
