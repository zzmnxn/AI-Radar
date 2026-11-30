from hashlib import sha256

from datetime import timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from .collect import CollectResult, Source
from .enrich import SourceDoc
from .research import parse_batch
from .research_cards import SynthCard
from .models import EvalResult, EvidenceMeta, RawItem


def demo_inputs(now):
    url = "https://example.org/radar-demo"
    title = "테스트용 · 문서 검색 결과에 원문 링크 추가"
    what = "검색 결과에서 근거가 된 문단을 바로 열 수 있다."
    why = "답변을 검토할 때 근거가 나온 위치를 빠르게 찾을 수 있다."
    first = "The demo links each search result to the original source paragraph."
    second = "Reviewers can quickly locate the evidence for each answer."
    text = f"{first} {second}"
    source = Source(
        id="demo",
        name="테스트용 소스",
        org="AI Radar 데모",
        type="rss",
        url=url,
        source_class="official",
        discovery_mode="keyword",
        supports_range=False,
        trust=5,
        status="candidate",
        expected_cadence_days=1,
        auth="none",
        terms_note="Synthetic preview data.",
    )
    item = RawItem(
        item_id=sha256(url.encode()).hexdigest(),
        source_id=source.id,
        source_class=source.source_class,
        url=url,
        canonical_url=url,
        title=title,
        published_at=now,
        first_seen_at=now,
    )
    doc = SourceDoc(
        text=text,
        evidence=EvidenceMeta(
            url=url,
            final_url=url,
            http_status=200,
            content_type="text/plain",
            fetched_at=now,
            text_sha256=sha256(text.encode()).hexdigest(),
            chars=len(text),
            truncated=False,
        ),
    )
    evaluation = EvalResult(
        scores=dict(practical=4, impact=4, novelty=3, trust=4, interest=4),
        title_ko=title,
        category="새 AI 서비스",
        tags=["문서 검색", "출처"],
        what=[what],
        why=[why],
        how=[],
        availability="unknown",
        access={"type": "unknown"},
        claims=[
            dict(
                role=role,
                sentence_index=0,
                text=sentence,
                evidence_url=url,
                evidence_quote=quote,
            )
            for role, sentence, quote in [("what", what, first), ("why", why, second)]
        ],
    )
    return (
        [CollectResult(source, "complete", [item])],
        lambda item, *, now: doc,
        lambda item, doc: evaluation,
    )


def demo_research(now):
    """Synthetic landing rows, model and page fetch for the offline preview."""
    url = "https://example.org/radar-demo"
    title = "테스트용 · 문서 검색 결과에 원문 링크 추가"
    quote = "The demo links each search result to the original source paragraph."
    what = "검색 결과에서 근거가 된 문단을 바로 열 수 있다."

    def load(batch_date):
        finding = {
            "schema_version": "radar-landing-v1",
            "title": title,
            "original_url": url,
            "what": what,
            "why": "근거 위치를 빠르게 찾을 수 있다.",
            "claims": [{"field": "what", "claim": what, "url": url, "quote": quote}],
            "importance": {"level": 4},
            "value_axes": ["worth_trying"],
            "agent_claimed_status": "official_confirmed",
        }
        received = now.astimezone(ZoneInfo("Asia/Seoul")) - timedelta(hours=2)
        rows = [
            dict(
                run_id=f"claude_scheduled:{batch_date}:A",
                entry_key=key,
                agent="claude_scheduled",
                slot="A",
                entry_type=kind,
                received_at=received,
                payload=payload,
            )
            for key, kind, payload in [
                ("f:demo", "finding", finding),
                ("__completed__", "run_completed", {"finding_count": 1}),
            ]
        ]
        return parse_batch(rows, batch_date)

    def synthesize(payload):
        return SynthCard(
            title_ko=title,
            category="새 AI 서비스",
            tags=["문서 검색", "출처"],
            tier="worth_trying",
            what=[{"text": what, "claim_ids": [payload["claims"][0]["id"]]}],
            why=[],
            how=[],
            detail=None,
            constraints=[],
            blocks=[],
            detail_blocks=[],
            interest_fit=2,
            actively_exploited=False,
        )

    def fetch(item, *, now):
        return SourceDoc(
            text=quote,
            evidence=EvidenceMeta(
                url=item.url,
                final_url=item.url,
                http_status=200,
                content_type="text/plain",
                fetched_at=now,
                text_sha256=sha256(quote.encode()).hexdigest(),
                chars=len(quote),
                truncated=False,
            ),
        )

    evaluator = SimpleNamespace(
        cluster=lambda listing, recent: [],
        judge=lambda rows: ["supported"] * len(rows),
        synthesize=synthesize,
        headline=lambda cards: None,
        concepts=lambda rows: {},
        last_budget_block=False,
    )
    return load, evaluator, fetch
