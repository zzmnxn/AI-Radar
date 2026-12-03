from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field

from .models import Contract, Count, EmergingItem

KST = ZoneInfo("Asia/Seoul")


class TrendRow(Contract):
    date: date
    tag: str
    # "candidate" rows are legacy title n-grams; they are kept readable but ignored.
    kind: Literal["taxonomy", "concept", "candidate"]
    events: Count
    independent_orgs: Count
    active_sources: Count
    # Retain evidence for unique event and org counts across discovery days.
    event_ids: list[str] = Field(default_factory=list)
    orgs: list[str] = Field(default_factory=list)


class TrendDay(Contract):
    date: date
    active_sources: Count
    rows: list[TrendRow]


def emerging(history: Iterable[TrendDay], today: date) -> list[EmergingItem]:
    recent = Counter()
    baseline = Counter()
    recent_exposure = baseline_exposure = baseline_days = 0
    first_seen = {}
    discovery_ids = defaultdict(set)
    discovery_orgs = defaultdict(set)
    for day in sorted(history, key=lambda day: day.date):
        age = (today - day.date).days
        if age < 0:
            continue
        if age < 7:
            recent_exposure += day.active_sources
        elif age < 97 and day.active_sources:
            baseline_exposure += day.active_sources
            baseline_days += 1
        for row in day.rows:
            if row.kind != "concept":
                continue
            first_seen.setdefault(row.tag, day.date)
            if age < 14:
                discovery_ids[row.tag].update(row.event_ids)
                discovery_orgs[row.tag].update(row.orgs)
            if day.active_sources:
                if age < 7:
                    recent[row.tag] += row.events
                elif age < 97:
                    baseline[row.tag] += row.events

    ranked = []
    discoveries = set()
    for tag, ids in discovery_ids.items():
        org_count = len(discovery_orgs[tag])
        if (today - first_seen[tag]).days < 14 and len(ids) >= 2 and org_count >= 2:
            discoveries.add(tag)
            ranked.append(
                (
                    0,
                    -len(ids),
                    -org_count,
                    tag,
                    EmergingItem(
                        tag=tag,
                        kind="discovery",
                        reason_ko=f"최근 14일 동안 독립 조직 {org_count}곳의 사건 {len(ids)}건에서 처음 나타났습니다.",
                    ),
                )
            )

    if baseline_days >= 30 and recent_exposure:
        for tag, count in recent.items():
            prior = baseline[tag]
            if (
                tag in discoveries
                or count < 3
                or count * baseline_exposure < 2 * prior * recent_exposure
            ):
                continue
            reason = (
                f"최근 7일 사건 {count}건으로, 소스 수를 보정한 발생률이 기준 기간의 2배 이상입니다."
                if prior
                else f"기준 기간에는 사건이 없었고 최근 7일에 {count}건이 발생했습니다."
            )
            ranked.append(
                (
                    1,
                    -count,
                    0,
                    tag,
                    EmergingItem(
                        tag=tag,
                        kind="watch",
                        reason_ko=reason,
                    ),
                )
            )
    return [entry[-1] for entry in sorted(ranked)[:3]]
