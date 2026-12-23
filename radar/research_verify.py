"""Check every research claim against the original page before it can be shown."""

import sys
from typing import Literal
from urllib.parse import urlsplit

from .enrich import claim_window, enrich
from .http import FetchError
from .models import Claim, Contract, EvidenceMeta, RawItem
from .normalize import canonical_url
from .research_events import ResearchEvent

Status = Literal[
    "supported", "partial", "unsupported", "nei", "unfetched", "community_unverified"
]
# Reddit blocks fetching; its claims are shown only as unverified community talk.
COMMUNITY_HOSTS = ("reddit.com", "redd.it")
JUDGE_BATCH = 10


class ClaimVerdict(Contract):
    claim_ref: str
    status: Status


class CheckedEvent(Contract):
    event: ResearchEvent
    verdicts: list[ClaimVerdict]
    evidence: list[EvidenceMeta]
    verification: Literal["verified", "partial", "community"] | None = None
    rejection: str | None = None


def claim_refs(event):
    """Stable (claim_ref, claim) pairs for every member claim of the event."""
    return [
        (f"{member.entry_key}#{index}", claim)
        for member in event.members
        for index, claim in enumerate(member.finding.claims)
    ]


def is_community(url):
    host = (urlsplit(str(url)).hostname or "").rstrip(".")
    return any(host == h or host.endswith(f".{h}") for h in COMMUNITY_HOSTS)


class _Sources:
    """Each URL is fetched once per run; texts live in memory only."""

    def __init__(self, now, fetch, limit):
        self.now, self.fetch, self.limit = now, fetch, limit
        self.docs = {}

    def get(self, url):
        if url in self.docs:
            return self.docs[url]
        if len(self.docs) >= self.limit:
            return None
        try:
            item = RawItem(
                item_id=url,
                source_id="research",
                source_class="official",
                url=url,
                canonical_url=canonical_url(url),
                title="research",
                first_seen_at=self.now,
            )
            doc = self.fetch(item, now=self.now)
        except FetchError as error:
            doc = None
            print(f"research fetch failed: {error}", file=sys.stderr)
        self.docs[url] = doc
        return doc


def _check(claim, doc):
    """Return (status, judge row); a row means the judge still has to decide."""
    if doc is None:
        return "unfetched", None
    if not claim.quote:
        return "unsupported", None
    quote, window, numbers_match = claim_window(
        Claim(
            role="what",
            text=claim.claim,
            evidence_url=doc.evidence.url,
            evidence_quote=claim.quote,
        ),
        doc,
    )
    if not quote:
        return "unsupported", None
    if not numbers_match:
        return "partial", None
    row = dict(role=claim.field, claim=claim.claim, quote=quote, context=window)
    return None, row


def _event_verdict(pairs, statuses):
    what = [statuses[ref] for ref, claim in pairs if claim.field == "what"]
    if "supported" in what:
        rest = set(statuses.values()) - {"community_unverified"}
        return ("verified" if rest == {"supported"} else "partial"), None
    if what and set(what) == {"community_unverified"}:
        return "community", None
    return None, "what_unsupported"


def _ask(judge, rows):
    """One status per row; None where the judge gave no usable answer."""
    # A failed call would drop a good event, so ask once more.
    for _ in range(2):
        answers = judge(rows)
        if answers is not None:
            break
    if answers is None:
        return [None] * len(rows)
    if len(answers) == len(rows):
        return answers
    # The model skipped or added a verdict, and the same batch tends to fail again.
    if len(rows) == 1:
        return [None]
    half = len(rows) // 2
    return _ask(judge, rows[:half]) + _ask(judge, rows[half:])


def _verify(event, judge, sources):
    pairs = claim_refs(event)
    statuses, pending, evidence = {}, [], {}
    for ref, claim in pairs:
        if is_community(claim.url):
            statuses[ref] = "community_unverified"
            continue
        doc = sources.get(str(claim.url))
        if doc:
            evidence[str(claim.url)] = doc.evidence
        status, row = _check(claim, doc)
        if row:
            pending.append((ref, row))
        else:
            statuses[ref] = status
    failed = False
    for start in range(0, len(pending), JUDGE_BATCH):
        batch = pending[start : start + JUDGE_BATCH]
        answers = _ask(judge, [row for _, row in batch])
        failed = failed or None in answers
        statuses.update(
            {ref: answer or "nei" for (ref, _), answer in zip(batch, answers)}
        )
    verification, rejection = _event_verdict(pairs, statuses)
    if failed and rejection:
        rejection = "judge_failed"
    return CheckedEvent(
        event=event,
        verdicts=[ClaimVerdict(claim_ref=r, status=statuses[r]) for r, _ in pairs],
        evidence=list(evidence.values()),
        verification=verification,
        rejection=rejection,
    )


def verifier(judge, *, now, max_fetches, fetch=enrich):
    """One event at a time, sharing fetched pages and the fetch cap."""
    sources = _Sources(now, fetch, max_fetches)
    return lambda event: _verify(event, judge, sources)


def verify_events(events, judge, *, now, max_fetches, fetch=enrich):
    check = verifier(judge, now=now, max_fetches=max_fetches, fetch=fetch)
    return [check(event) for event in events]
