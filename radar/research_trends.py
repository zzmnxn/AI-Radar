"""Emerging concepts from research finding titles.

Kept apart from the old collection history: there the denominator was the
number of collected sources, here it is the number of research runs.
"""

from collections import defaultdict
from urllib.parse import urlsplit

from pydantic import Field

from .models import EmergingSource
from .research_cards import _published_at
from .storage import write_json_atomic
from .trends import TrendDay, TrendRow, emerging


class ResearchTrendDay(TrendDay):
    # Titles and links of the day's tagged events, for the briefing's evidence list.
    refs: dict[str, EmergingSource] = Field(default_factory=dict)


def _org(url):
    """Independent origin of a finding: repository owner on GitHub, else the host."""
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    owner = parts.path.strip("/").split("/")[0]
    if host in {"github.com", "raw.githubusercontent.com"} and owner:
        return owner.lower()
    return host


def _reference(event):
    member = event.members[0]
    url = str(member.finding.original_url)
    return EmergingSource(
        event_id=event.event_id,
        title=member.finding.title,
        org=_org(url),
        url=url,
        published_at=_published_at(event.members),
    )


def record_research_trends(directory, day, events, active_runs, concepts, allow=None):
    """Store the day's concepts and return the briefing's emerging list."""
    try:
        found = concepts([(e.event_id, e.members[0].finding.title) for e in events])
    except Exception:
        found = {}
    ids, orgs, refs = defaultdict(set), defaultdict(set), {}
    for event in events:
        for tag in {t.casefold().strip() for t in found.get(event.event_id, [])} - {""}:
            ids[tag].add(event.event_id)
            orgs[tag].update(_org(str(m.finding.original_url)) for m in event.members)
            refs[event.event_id] = _reference(event)
    today = ResearchTrendDay(
        date=day,
        active_sources=active_runs,
        rows=[
            TrendRow(
                date=day,
                tag=tag,
                kind="concept",
                events=len(ids[tag]),
                independent_orgs=len(orgs[tag]),
                active_sources=active_runs,
                event_ids=sorted(ids[tag]),
                orgs=sorted(orgs[tag]),
            )
            for tag in sorted(ids)
        ],
        refs=refs,
    )
    history = {}
    for path in sorted(directory.glob("*.json")):
        past = ResearchTrendDay.model_validate_json(path.read_bytes())
        history[past.date] = past
    history[day] = today
    write_json_atomic(directory / f"{day}.json", today.model_dump(mode="json"))
    results = emerging(history.values(), day)
    for result in results:
        window = 14 if result.kind == "discovery" else 7
        sources = {}
        for past in history.values():
            if 0 <= (day - past.date).days < window:
                for row in past.rows:
                    if row.tag == result.tag:
                        sources.update(
                            (i, past.refs[i]) for i in row.event_ids if i in past.refs
                        )
        result.sources.extend(
            sources[key]
            for key in sorted(sources)
            # Older history was stored before the credibility gate.
            if allow is None or allow(sources[key].url)
        )
    # A concept with no credible evidence left is not shown.
    return [r for r in results if allow is None or r.sources]
