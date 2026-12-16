"""Format AI Radar daily briefings and weekly editions as Discord card messages and deliver via webhook."""

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from .editorial.build import TIERS, check_editorial
from .editorial.models import (
    ARCHIVE_PATH,
    EditorialArchiveV1,
    EditorialFeedV1,
    EditionWeeklyV1,
)
from .models import BriefingV2, Manifest, ResearchCard, load_briefing
from .editorial.weekly import weekly_path
from .publish import EDITORIAL_MANIFEST

FIRST_ISSUE = date(2026, 11, 18)
DEFAULT_COLOR = 0x16533B
TIER_COLORS = {
    "must_know": 0x16533B,
    "worth_trying": 0x0F766E,
    "worth_watching": 0x4B5563,
}
TIER_LABELS = {
    "must_know": "꼭 알아야 할 것",
    "worth_trying": "직접 써볼 것",
    "worth_watching": "지켜볼 것",
}
VERIFICATION_LABELS = {
    "verified": "검증됨",
    "partial": "일부 확인",
    "community": "커뮤니티 주장",
}
MAX_STORIES = 5
MAX_EMBEDS = 10
MAX_EMBED_TOTAL_CHARS = 5800
MAX_DIGEST_TOOLS = 3
MAX_LINK_CHARS = 200
# Tried in order until the weekly message fits MAX_EMBED_TOTAL_CHARS.
WEEKLY_REASON_LIMITS = (200, 140, 90, 60)
_CITATION_RE = re.compile(
    r"\s*\[(?:f:[a-zA-Z0-9_.:/#-]+(?:\s*,\s*f:[a-zA-Z0-9_.:/#-]+)*)\]"
)


@dataclass(frozen=True)
class _CardEntry:
    headline: str
    hook: str | None
    what: str
    why: str | None
    category: str | None
    tier: str | None
    score: float | None
    verification: str | None
    detail_key: str | None
    source_url: str | None


def _issue_number(day: date) -> int:
    return max((day - FIRST_ISSUE).days + 1, 1)


def _strip_citations(text: str) -> str:
    return _CITATION_RE.sub("", text).strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "…"


def _normalize_page_url(page_url: str | None) -> str | None:
    if not page_url:
        return None
    stripped = page_url.strip()
    parts = urlsplit(stripped)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None
    return stripped.rstrip("/") + "/"


def _embed_chars(embed: dict[str, Any]) -> int:
    total = len(embed.get("title", "")) + len(embed.get("description", ""))
    if footer := embed.get("footer"):
        total += len(footer.get("text", ""))
    if author := embed.get("author"):
        total += len(author.get("name", ""))
    for field in embed.get("fields", ()):
        total += len(field.get("name", "")) + len(field.get("value", ""))
    return total


def _enforce_total_limit(embeds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total = sum(_embed_chars(embed) for embed in embeds)
    if total <= MAX_EMBED_TOTAL_CHARS:
        return embeds

    # First trim optional "왜 볼 만할까" fields from bottom cards up.
    for embed in reversed(embeds[1:]):
        fields = embed.get("fields", [])
        for index, field in enumerate(fields):
            if field.get("name") == "왜 볼 만할까":
                removed = fields.pop(index)
                total -= len(removed["name"]) + len(removed["value"])
                if not fields:
                    embed.pop("fields", None)
                if total <= MAX_EMBED_TOTAL_CHARS:
                    return embeds
                break

    # If still over budget, trim descriptions on story cards.
    for embed in reversed(embeds[1:]):
        desc = embed.get("description", "")
        if len(desc) > 160 and total > MAX_EMBED_TOTAL_CHARS:
            excess = total - MAX_EMBED_TOTAL_CHARS
            new_len = max(120, len(desc) - excess)
            trimmed = _truncate(desc, new_len)
            total -= len(desc) - len(trimmed)
            embed["description"] = trimmed
    return embeds


def _load_archive_keys(data: Path) -> tuple[dict[str, str], dict[str, str]]:
    archive_path = data / ARCHIVE_PATH
    if not archive_path.is_file():
        return {}, {}
    try:
        archive = EditorialArchiveV1.model_validate_json(archive_path.read_bytes())
    except (OSError, ValueError):
        return {}, {}
    by_tech = {item.technology_id: item.detail_key for item in archive.items}
    by_card = {item.representative_card_id: item.detail_key for item in archive.items}
    return by_tech, by_card


def _stories_from_editorial(
    data: Path,
    day: date,
    briefing,
    editorial_manifest,
    by_tech: dict[str, str],
) -> list[_CardEntry] | None:
    feed_key = f"editorial/feeds/{day.isoformat()}.json"
    if feed_key not in editorial_manifest.files:
        return None
    feed_path = data / feed_key
    if not feed_path.is_file():
        return None
    feed = EditorialFeedV1.model_validate_json(feed_path.read_bytes())
    cards_by_id = {card.card_id: card for card in briefing.cards}
    entries: list[_CardEntry] = []
    for story in feed.stories[:MAX_STORIES]:
        card = cards_by_id.get(story.primary_card_id)
        hook = story.hook if story.hook != "Research 브리핑에서 선정" else None
        entries.append(
            _CardEntry(
                headline=story.headline,
                hook=hook,
                what=_strip_citations(story.what.text),
                why=_strip_citations(story.why.text) if story.why else None,
                category=card.category if card else None,
                tier=card.tier if isinstance(card, ResearchCard) else None,
                score=card.score if card else None,
                verification=(
                    card.verification if isinstance(card, ResearchCard) else None
                ),
                detail_key=by_tech.get(story.technology_id),
                source_url=str(card.sources[0].url) if card and card.sources else None,
            )
        )
    return entries


def _stories_from_briefing(briefing, by_card: dict[str, str]) -> list[_CardEntry]:
    if isinstance(briefing, BriefingV2):
        ordered = sorted(
            briefing.cards,
            key=lambda card: (TIERS[card.tier], -card.score, card.card_id),
        )
    else:
        ordered = sorted(
            briefing.cards,
            key=lambda card: (-card.score, card.card_id),
        )

    entries: list[_CardEntry] = []
    seen_events: set[str] = set()
    for card in ordered:
        if card.event_id in seen_events:
            continue
        seen_events.add(card.event_id)
        if isinstance(card, ResearchCard):
            what = _strip_citations(card.what[0].text)
            why = _strip_citations(card.why[0].text) if card.why else None
            tier: str | None = card.tier
            verification: str | None = card.verification
        else:
            what = card.what[0]
            why = card.why[0] if card.why else None
            tier = None
            verification = card.verification_summary.level
        entries.append(
            _CardEntry(
                headline=card.title_ko,
                hook=None,
                what=what,
                why=why,
                category=card.category,
                tier=tier,
                score=card.score,
                verification=verification,
                detail_key=by_card.get(card.card_id),
                source_url=str(card.sources[0].url) if card.sources else None,
            )
        )
        if len(entries) >= MAX_STORIES:
            break
    return entries


def build_discord_payload(
    data: Path,
    *,
    target_date: date | None = None,
    page_url: str | None = None,
) -> dict[str, Any] | None:
    """Build a Discord webhook payload for the given or latest published briefing."""
    manifest_path = data / "manifest.json"
    if not manifest_path.is_file():
        return None
    manifest = Manifest.model_validate_json(manifest_path.read_bytes())
    if manifest.published is None:
        return None

    day = target_date or manifest.published.date
    briefing_path = data / f"briefings/{day.isoformat()}.json"
    if not briefing_path.is_file():
        raise FileNotFoundError(f"Missing briefing for {day.isoformat()}")
    briefing = load_briefing(briefing_path.read_bytes())

    base_url = _normalize_page_url(page_url)
    archive_url = f"{base_url}#archive/{day.isoformat()}" if base_url else None
    explore_url = f"{base_url}#explore" if base_url else None

    stories: list[_CardEntry] | None = None
    by_tech: dict[str, str] = {}
    by_card: dict[str, str] = {}
    if (data / EDITORIAL_MANIFEST).is_file():
        try:
            editorial_manifest = check_editorial(data, manifest.published)
        except (OSError, ValueError):
            editorial_manifest = None
        else:
            by_tech, by_card = _load_archive_keys(data)
            stories = _stories_from_editorial(
                data, day, briefing, editorial_manifest, by_tech
            )
    if stories is None:
        if not by_card:
            _, by_card = _load_archive_keys(data)
        stories = _stories_from_briefing(briefing, by_card)

    issue_no = _issue_number(day)
    header_lines = [f"**{briefing.headline_ko}**"]
    if stories:
        total_cards = len(briefing.cards)
        if total_cards > len(stories):
            header_lines.append(
                f"오늘의 카드뉴스 {len(stories)}건 (전체 브리핑 {total_cards}건 중 선별)"
            )
        else:
            header_lines.append(f"오늘의 카드뉴스 {len(stories)}건")
        if base_url:
            header_lines.append(
                f"[오늘의 브리핑 열기]({base_url}) · [전체 아카이브 보기]({archive_url})"
            )
    else:
        header_lines.append("오늘은 주목할 새 소식이 없어요.")
        if explore_url:
            header_lines.append(f"[Explore에서 더 보기]({explore_url})")

    header_embed: dict[str, Any] = {
        "title": _truncate(
            f"오늘의 AI 레이더 · {day.isoformat()} (No.{issue_no})", 256
        ),
        "description": _truncate("\n".join(header_lines), 4096),
        "color": DEFAULT_COLOR,
        "footer": {"text": "AI Radar · 매일 브리핑 카드뉴스"},
    }
    if base_url:
        header_embed["url"] = base_url

    embeds: list[dict[str, Any]] = [header_embed]
    for index, entry in enumerate(stories, start=1):
        story_page_url = (
            f"{base_url}#tech/{quote(entry.detail_key, safe='')}"
            if base_url and entry.detail_key
            else archive_url
        )
        card_url = story_page_url or entry.source_url

        meta_parts = [
            part
            for part in (
                entry.category,
                TIER_LABELS.get(entry.tier) if entry.tier else None,
                f"{round(entry.score)}점" if entry.score is not None else None,
                VERIFICATION_LABELS.get(entry.verification)
                if entry.verification
                else None,
            )
            if part
        ]
        body_parts: list[str] = []
        if meta_parts:
            body_parts.append(" · ".join(meta_parts))
        if entry.hook and entry.hook != entry.what:
            body_parts.append(entry.hook)
        body_parts.append(entry.what)

        embed: dict[str, Any] = {
            "title": _truncate(f"{index}. {entry.headline}", 256),
            "description": _truncate("\n\n".join(body_parts), 4096),
            "color": TIER_COLORS.get(entry.tier or "", DEFAULT_COLOR),
        }
        if card_url:
            embed["url"] = card_url

        fields: list[dict[str, Any]] = []
        if entry.why:
            fields.append(
                {
                    "name": "왜 볼 만할까",
                    "value": _truncate(entry.why, 1024),
                    "inline": False,
                }
            )
        link_parts: list[str] = []
        if story_page_url:
            link_parts.append(f"[사이트에서 확인]({story_page_url})")
        if entry.source_url:
            link_parts.append(f"[원문 보기]({entry.source_url})")
        if link_parts:
            fields.append(
                {
                    "name": "링크",
                    "value": _truncate(" · ".join(link_parts), 1024),
                    "inline": False,
                }
            )
        if fields:
            embed["fields"] = fields
        embeds.append(embed)

    embeds = _enforce_total_limit(embeds[:MAX_EMBEDS])
    return {"username": "AI Radar", "embeds": embeds}


def _weekly_fields(picks, metric, base_url, by_card, limit):
    fields = []
    for index, pick in enumerate(picks, start=1):
        link = (
            f"{base_url}#tech/{quote(by_card[pick.card_id], safe='')}"
            if base_url and pick.card_id in by_card
            else str(pick.url or "")
        )
        reason = _strip_citations(pick.reason or pick.what or "")
        lines = [metric(pick), _truncate(" ".join(reason.split()), limit)]
        if link and len(link) <= MAX_LINK_CHARS:
            lines.append(f"[자세히 보기]({link})")
        fields.append(
            {
                "name": _truncate(f"{index}. {pick.title or '제목 없음'}", 100),
                "value": "\n".join(line for line in lines if line) or "-",
                "inline": False,
            }
        )
    return fields


def _star_line(pick):
    if pick.delta_7d is None:
        return ""
    return f"⭐ 별 {pick.delta_7d:+,} ({pick.delta_days or 7}일)"


def _reaction_line(pick):
    return f"💬 Hacker News {pick.hn_points:,}점" if pick.hn_points else ""


def build_weekly_payload(
    data: Path, week: str, *, page_url: str | None = None
) -> dict[str, Any] | None:
    """Build the webhook payload for a published weekly edition, or None."""
    manifest_path = data / "manifest.json"
    if not manifest_path.is_file() or not (data / EDITORIAL_MANIFEST).is_file():
        return None
    published = Manifest.model_validate_json(manifest_path.read_bytes()).published
    key = weekly_path(week)
    try:
        # Only announce what the site will show: an invalid set is not deployed.
        if key not in check_editorial(data, published).files:
            return None
    except (OSError, ValueError):
        return None
    edition = EditionWeeklyV1.model_validate_json((data / key).read_bytes())

    base_url = _normalize_page_url(page_url)
    week_url = f"{base_url}#week/{edition.week}" if base_url else None
    _, by_card = _load_archive_keys(data)
    title = f"이번 주 AI Radar · {edition.range_start:%m/%d}–{edition.range_end:%m/%d}"
    digest_lines = []
    if edition.digest:
        # Count change lines, the same number the week page shows per tool.
        total = sum(len(group.changes) for group in edition.digest)
        top = sorted(edition.digest, key=lambda group: -len(group.changes))
        names = " · ".join(
            f"{_truncate(group.product.rsplit('/', 1)[-1], 60)} {len(group.changes)}"
            for group in top[:MAX_DIGEST_TOOLS]
        )
        digest_lines = [
            f"도구 {len(edition.digest)}곳에서 변경 {total}건.",
            f"많이 바뀐 곳: {names}",
        ]
        if week_url:
            digest_lines.append(f"[제품별 변경 전체 보기]({week_url})")
    empty = not (
        edition.rising or edition.discussed or edition.digest or edition.resurging
    )
    resurging_lines = [
        f"• **{_truncate(item.title, 60)}** — 지난 7일 {item.delta_7d:+,} "
        f"(전주 {item.prev_delta_7d:+,})"
        for item in edition.resurging
    ]

    for limit in WEEKLY_REASON_LIMITS:
        header: dict[str, Any] = {
            "title": title,
            "description": "이번 주는 새로 실린 소식이 없어요."
            if empty
            else "지난주 흐름을 모았어요.",
            "color": DEFAULT_COLOR,
            "footer": {"text": "AI Radar · 주간 호"},
        }
        if week_url:
            header["url"] = week_url
            header["description"] += f"\n[이번 주 호 열기]({week_url})"
        embeds = [header]
        for name, color, picks, metric in (
            ("급상승 도구", "worth_trying", edition.rising, _star_line),
            ("반응 큰 글", "worth_watching", edition.discussed, _reaction_line),
        ):
            if picks:
                embeds.append(
                    {
                        "title": name,
                        "color": TIER_COLORS[color],
                        "fields": _weekly_fields(
                            picks, metric, base_url, by_card, limit
                        ),
                    }
                )
        if resurging_lines:
            # Right after the rising tools, when there are any.
            embeds.insert(
                2 if edition.rising else 1,
                {
                    "title": "다시 뜨는 도구",
                    "color": TIER_COLORS["worth_trying"],
                    "description": "\n".join(resurging_lines),
                },
            )
        if digest_lines:
            embeds.append(
                {
                    "title": "제품별 변경",
                    "color": DEFAULT_COLOR,
                    "description": "\n".join(digest_lines),
                }
            )
        if sum(map(_embed_chars, embeds)) <= MAX_EMBED_TOTAL_CHARS:
            break
    return {"username": "AI Radar", "embeds": embeds}


def send_discord_webhook(
    webhook_url: str,
    payload: dict[str, Any],
    *,
    timeout: int = 15,
) -> int:
    """POST a JSON payload to a Discord webhook without leaking the URL on errors."""
    parts = urlsplit(webhook_url.strip())
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError("Invalid Discord webhook URL")

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        webhook_url.strip(),
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "AI-Radar/0.1",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Discord webhook returned HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise RuntimeError(
            f"Discord webhook request failed ({type(exc).__name__})"
        ) from None
    if not 200 <= status < 300:
        raise RuntimeError(f"Discord webhook returned HTTP {status}")
    return status


def notify_discord(
    data: Path,
    *,
    webhook_url: str | None = None,
    page_url: str | None = None,
    target_date: date | None = None,
    week: str | None = None,
) -> str:
    """Send today's briefing, or the given week's edition, when configured."""
    url = (
        webhook_url
        if webhook_url is not None
        else os.environ.get("DISCORD_WEBHOOK_URL")
    )
    if not url or not url.strip():
        return "skipped_no_webhook"
    if week:
        payload = build_weekly_payload(data, week, page_url=page_url)
    else:
        payload = build_discord_payload(
            data, target_date=target_date, page_url=page_url
        )
    if payload is None:
        return "skipped_no_published"
    send_discord_webhook(url, payload)
    return "ok"
