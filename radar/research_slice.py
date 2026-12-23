"""Publish one briefing from the previous night's scheduled research."""

import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from fcntl import LOCK_EX, flock
from pathlib import Path
from statistics import median
from uuid import uuid4
from zoneinfo import ZoneInfo

from .assemble import briefing_path
from .discover.github import repo_key
from .models import (
    AgentRun,
    BriefingV2,
    Coverage,
    LastRun,
    Manifest,
    ResearchExplanation,
    SourceCounts,
    load_briefing,
)
from .publish import injection
from .research import CODE_DISCOVER, SCHEDULED_AGENTS, SLOTS, BatchFinding, parse_batch
from .research_cards import build_card
from .research_events import group_events
from .research_select import select_cards
from .research_trends import record_research_trends
from .research_verify import verifier
from .select import recent_shown
from .slice import _publish_archive, validate_snapshot
from .storage import write_json_atomic

KST = ZoneInfo("Asia/Seoul")
RECENT_DAYS = 7
RECENT_CARDS = 150
QUIET = "주목할 변화 적음"
SLOT_PROMPTS = Path(__file__).resolve().parents[1] / "prompts" / "research"


def recent_events(data, day, published):
    """Cards of the last week, newest first, for the model to match against."""
    rows = {}
    for offset in range(1, RECENT_DAYS + 1):
        name = briefing_path(day - timedelta(days=offset))
        if published is None or name not in published.files:
            continue
        briefing = load_briefing((data / name).read_bytes())
        if not isinstance(briefing, BriefingV2):
            continue
        for card in briefing.cards:
            rows.setdefault(
                card.event_id,
                dict(
                    event_id=card.event_id,
                    revision=card.revision,
                    title=card.title_ko,
                    what=card.what[0].text[:100],
                ),
            )
    return list(rows.values())[:RECENT_CARDS]


def _priority(event):
    # The most important events are processed first, so a budget cut drops the tail.
    return (
        -max(m.finding.importance.level for m in event.members),
        -len(event.agents),
        -len(event.members),
        event.event_id,
    )


def _member_passes(member, allow):
    """The original and one source of `what` must both survive the gate.

    A finding without a `what` claim is left to verification, which names it.
    """
    if member.agent == CODE_DISCOVER and member.finding.signals is not None:
        return True  # Discovery already checks public visibility, stars and README.
    finding = member.finding
    original = allow(finding.original_url)
    if original is False or original is None:
        return original
    what = [allow(c.url) for c in finding.claims if c.field == "what"]
    if not what or any(what):
        return original
    return None if None in what else False


def _capped(events, allow):
    """Event ids that only one agent found and no trusted original backs."""
    return {
        e.event_id
        for e in events
        if len(e.agents) < 2
        and not any(_member_passes(m, allow) is True for m in e.members)
    }


def _credible(events, allow):
    """Keep only credible members; return (events, [(event, reason) dropped])."""
    kept, dropped = [], []
    for event in events:
        results = [(m, _member_passes(m, allow)) for m in event.members]
        members = [m for m, passed in results if passed]
        if members:
            kept.append(event.model_copy(update={"members": members}))
        else:
            unknown = any(passed is None for _, passed in results)
            reason = "credibility_unchecked" if unknown else "not_credible"
            dropped.append((event, reason))
    return kept, dropped


def _coverage(batch):
    def runs(rows):
        return [AgentRun(agent=r.agent, slot=r.slot) for r in rows]

    missing = [r for r in batch.runs if r.missing]
    return Coverage(
        runs_expected=len(batch.runs),
        runs_seen=len(batch.runs) - len(missing),
        missing=runs(missing),
        incomplete=runs(r for r in batch.runs if r.incomplete),
        rejected_rows=len(batch.rejected),
    )


def _prompt_drift(batch, warnings):
    seen = defaultdict(set)
    for row in batch.findings:
        if row.agent in SCHEDULED_AGENTS and row.slot in SLOTS:
            version = row.finding.prompt_version
            seen[row.agent, row.slot].add(
                version if version and version.strip() else None
            )

    expected = {}
    for slot in sorted({slot for _, slot in seen}):
        try:
            text = (SLOT_PROMPTS / f"slot-{slot.lower()}.md").read_text(
                encoding="utf-8"
            )
        except (OSError, UnicodeError):
            text = ""
        match = re.search(r"(?m)^[^\n]*\bPrompt version `([^`\s]+)`[ \t]*$", text)
        if match:
            expected[slot] = match[1]
        else:
            warnings.append(f"slot {slot}: canonical prompt version unavailable")

    return [
        {
            "agent": agent,
            "slot": slot,
            "seen": sorted(versions, key=lambda version: version or ""),
            "expected": expected[slot],
        }
        for (agent, slot), versions in sorted(seen.items())
        if slot in expected and versions != {expected[slot]}
    ]


def _explanation_sections(explanation):
    if not isinstance(explanation, ResearchExplanation):
        return []
    return [
        value
        for text in explanation.model_dump(exclude_none=True).values()
        if (value := text.strip()) and value.rstrip(".") != "확인 안 됨"
    ]


def run_research(
    data,
    now,
    *,
    load,
    evaluator,
    fetch,
    settings,
    allow,
    force=False,
    stats=None,
    discover=None,
):
    stats = {} if stats is None else stats
    staging = data / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    with (staging / "publish.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        return _run(
            data, now, load, evaluator, fetch, settings, allow, force, stats, discover
        )


def _with_discovery(data, day, now, batch, published, discover, stats):
    try:
        result = discover(data, day, batch, published)
    except Exception:  # GitHub failure, even an odd payload, never blocks the run.
        stats["github_discovery"] = {"rate_limited": False, "errors": ["unavailable"]}
        return batch
    stats["github_discovery"] = {
        "rate_limited": result.rate_limited,
        "errors": result.errors,
        "observations": len(result.snapshot),
        "candidates": len(result.findings),
    }
    for row in batch.findings:
        urls = (row.finding.original_url, *(claim.url for claim in row.finding.claims))
        for url in urls:
            if signal := result.signals.get(repo_key(url)):
                row.finding.signals = signal
                break
    findings = [
        BatchFinding(
            entry_key=f"github:{repo_key(finding.original_url)}",
            agent=CODE_DISCOVER,
            slot="D",
            received_at=now,
            finding=finding,
        )
        for finding in result.findings
    ]
    return batch.model_copy(update={"findings": [*batch.findings, *findings]})


def _retries(data, day, load, stats):
    """Yesterday's findings whose event failed on our side, not on its evidence.

    They were in yesterday's batch only, so without this the news is lost. A second
    failure is final: tomorrow looks these keys up in today's batch.
    """
    stats["retried"] = 0
    path = data / f"state/research/{day - timedelta(days=1)}.json"
    if not path.exists():
        return []
    keys = {
        key
        for row in json.loads(path.read_bytes())["events"]
        if row.get("rejection") == "judge_failed" or row.get("error")
        for key in row["entry_keys"]
    }
    if not keys:
        return []
    try:
        batch = load(day - timedelta(days=2))
    except Exception:  # Retrying is a bonus; today's research goes on.
        stats["warnings"].append("retry batch unavailable")
        return []
    found = [row for row in batch.findings if row.entry_key in keys]
    stats["retried"] = len(found)
    return found


def _run(data, now, load, evaluator, fetch, settings, allow, force, stats, discover):
    def enter(name):
        stats["stage"] = name
        injection(name)

    day: date = now.astimezone(KST).date()
    run_id = uuid4().hex
    path = data / "manifest.json"
    old = validate_snapshot(data) if path.exists() else None
    published = old.published if old else None
    counts = SourceCounts(active=0, complete=0, partial=0, failed=0)

    def finish(outcome, stage=None, snapshot=published, message=None):
        manifest = Manifest(
            published=snapshot,
            last_success_at=now
            if outcome == "ok"
            else (old.last_success_at if old else None),
            last_run=LastRun(
                run_id=run_id,
                date=day,
                started_at=now,
                finished_at=max(now, datetime.now(timezone.utc)),
                outcome=outcome,
                failed_stage=stage,
                message=message,
                sources=counts,
                prompt_drift=stats.get("prompt_drift", []),
            ),
        )
        write_json_atomic(path, manifest.model_dump(mode="json"))
        return manifest

    if published and (published.date > day or (published.date == day and not force)):
        return finish("skipped")

    batch_day = day - timedelta(days=1)
    try:
        enter("research")
        # Runs between 03:00 and 04:00 write the batch dated the day before publishing.
        batch = load(batch_day)
    except Exception:
        if discover:
            _with_discovery(
                data, day, now, parse_batch([], batch_day), published, discover, stats
            )
        raise
    warnings = list(batch.warnings)
    stats["warnings"] = warnings
    stats["prompt_drift"] = _prompt_drift(batch, warnings)
    if discover:
        batch = _with_discovery(data, day, now, batch, published, discover, stats)
    coverage = _coverage(batch)
    incomplete = len(coverage.incomplete)
    counts = SourceCounts(
        active=coverage.runs_expected,
        complete=coverage.runs_seen - incomplete,
        partial=incomplete,
        failed=len(coverage.missing),
    )
    stats.update(
        findings=len(batch.findings),
        rejected_rows=len(batch.rejected),
        runs_seen=coverage.runs_seen,
        finding_explanation_coverage=sum(
            len(_explanation_sections(row.finding.detailed_explanation)) >= 3
            for row in batch.findings
        )
        / len(batch.findings)
        if batch.findings
        else None,
        card_explanation_median_chars=None,
    )
    summary = f"runs={coverage.runs_seen}/{coverage.runs_expected}"
    if not batch.findings:
        return finish("failed", "research", message=summary)
    batch = batch.model_copy(
        update={"findings": [*batch.findings, *_retries(data, day, load, stats)]}
    )

    enter("cluster")
    shown = recent_shown(data, day, published)
    recent = recent_events(data, day, published)
    events, fallback = group_events(batch.findings, evaluator.cluster, recent=recent)
    # An event already shown at this revision has nothing new: skip before paying.
    seen = {(row["event_id"], row["revision"]) for row in shown}
    seen |= {(row["event_id"], row["revision"]) for row in recent}
    fresh = sorted(
        (e for e in events if (e.event_id, e.revision) not in seen), key=_priority
    )
    stats.update(
        events=len(events),
        unchanged=len(events) - len(fresh),
        cluster_fallback=fallback,
        observed_ids=sorted(e.event_id for e in events),
    )

    # Before trends and verification: dropped events cost no model calls.
    fresh, dropped = _credible(fresh, allow)
    unchecked = sum(reason == "credibility_unchecked" for _, reason in dropped)
    dropped_ids = {event.event_id for event, _ in dropped}
    stats["dropped_urls"] = sorted(
        str(m.finding.original_url) for e, _ in dropped for m in e.members
    )

    emerging = record_research_trends(
        data / "state/research_trends",
        day,
        [e for e in events if e.event_id not in dropped_ids],
        coverage.runs_seen,
        evaluator.concepts,
        allow,
    )

    check = verifier(
        evaluator.judge, now=now, max_fetches=settings.max_fetches, fetch=fetch
    )
    items, records = [], []
    rejected, failures, deferred = (
        Counter(reason for _, reason in dropped),
        Counter(),
        0,
    )
    for event, reason in dropped:
        records.append(
            dict(
                event_id=event.event_id,
                revision=event.revision,
                entry_keys=[m.entry_key for m in event.members],
                rejection=reason,
                urls=[str(m.finding.original_url) for m in event.members],
            )
        )
    for index, event in enumerate(fresh):
        enter("verify")
        checked = check(event)
        card = None
        blocked = checked.rejection == "judge_failed" and evaluator.last_budget_block
        if checked.rejection == "judge_failed":
            failures["verify"] += 1
        elif checked.rejection:
            rejected[checked.rejection] += 1
        else:
            enter("synthesize")
            card = build_card(
                checked,
                evaluator.synthesize,
                allow_partial_why=settings.allow_partial_why,
            )
            if card is None:
                blocked = evaluator.last_budget_block
                failures["synthesize"] += 1
        items.append((checked, card))
        failed = checked.rejection == "judge_failed" or (
            card is None and not checked.rejection
        )
        records.append(
            dict(
                error=(
                    getattr(evaluator, "last_error", None)
                    or getattr(evaluator, "last_failure", None)
                )
                if failed
                else None,
                event_id=event.event_id,
                revision=event.revision,
                entry_keys=[m.entry_key for m in event.members],
                verification=checked.verification,
                rejection=checked.rejection,
                card_id=card.card_id if card else None,
                verdicts=[v.model_dump() for v in checked.verdicts],
                evidence=[e.model_dump(mode="json") for e in checked.evidence],
            )
        )
        if blocked:
            deferred = len(fresh) - index
            break
    cards = [card for _, card in items if card]
    stats.update(
        candidate_ids=[e.event_id for e in fresh],
        analyzed=len(items),
        accepted=len(cards),
        deferred=deferred,
        rejected=dict(rejected),
        failures=dict(failures),
    )
    summary += (
        f" findings={len(batch.findings)} events={len(events)}"
        f" unchanged={stats['unchanged']} accepted={len(cards)} deferred={deferred}"
    )
    if fallback:
        summary += " cluster_fallback"
    for reason, count in sorted((rejected + failures).items()):
        summary += f" {reason}={count}"
    # Nothing verified is a quiet day; nothing processed because of us is a failure.
    if not cards and (deferred or failures or unchecked):
        return finish("failed", "budget" if deferred else "verify", message=summary)

    enter("select")
    selected = select_cards(items, shown, settings, _capped(fresh, allow))
    stats["selected"] = len(selected)
    if selected:
        stats["card_explanation_median_chars"] = median(
            sum(map(len, _explanation_sections(card.explanation))) for card in selected
        )
    enter("assemble")
    headline = (evaluator.headline(selected) if selected else None) or (
        "오늘의 AI 브리핑" if selected else QUIET
    )
    briefing = BriefingV2(
        schema_version=2,
        date=day,
        run_id=run_id,
        generated_at=now,
        headline_ko=headline,
        cards=selected,
        emerging=emerging,
        coverage=coverage,
    )
    enter("publish")
    write_json_atomic(
        data / f"state/research/{day.isoformat()}.json",
        {"run_id": run_id, "events": records},
    )
    return _publish_archive(
        data,
        published,
        briefing,
        shown,
        lambda snapshot: finish("ok", snapshot=snapshot, message=summary),
    )
