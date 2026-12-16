import io
import json
import os
import subprocess
import sys
import urllib.error
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from radar.discord import (
    MAX_EMBED_TOTAL_CHARS,
    _embed_chars,
    build_discord_payload,
    build_weekly_payload,
    notify_discord,
    send_discord_webhook,
)
from radar.editorial.build import publish_editorial
from radar.models import (
    BriefingV2,
    CardClaim,
    CitedSentence,
    Coverage,
    Manifest,
    ResearchCard,
    ResearchSource,
)

ROOT = Path(__file__).resolve().parents[1]


def _make_card(
    card_id: str,
    event_id: str,
    *,
    tier: str = "must_know",
    score: float = 90.0,
    title: str = "테스트 카드",
    what: str = "핵심 변경 사항이다.",
    why: str = "중요한 이유다.",
) -> ResearchCard:
    claim_what = f"f:{card_id}#0"
    claim_why = f"f:{card_id}#1"
    return ResearchCard(
        card_id=card_id,
        event_id=event_id,
        revision=1,
        title_ko=title,
        category="AI 코딩 도구",
        tags=["ai"],
        tier=tier,
        what=[CitedSentence(text=what, claim_ids=[claim_what])],
        why=[CitedSentence(text=why, claim_ids=[claim_why])],
        how=[],
        sources=[ResearchSource(url=f"https://example.com/{card_id}", title="Source")],
        found_by=[{"agent": "chatgpt_scheduled", "slot": "A"}],
        claims=[
            CardClaim(
                claim_id=claim_what,
                text=what,
                url=f"https://example.com/{card_id}",
                quote="source quote for what",
                status="supported",
            ),
            CardClaim(
                claim_id=claim_why,
                text=why,
                url=f"https://example.com/{card_id}",
                quote="source quote for why",
                status="supported",
            ),
        ],
        verification="verified",
        score=score,
    )


def _write_snapshot(
    tmp_path,
    cards: list[ResearchCard],
    *,
    day: date = date(2026, 12, 3),
    headline: str = "테스트 헤드라인",
    with_editorial: bool = False,
):
    from hashlib import sha256

    briefing = BriefingV2(
        schema_version=2,
        date=day,
        run_id="run-123",
        generated_at="2026-12-03T00:00:00Z",
        headline_ko=headline,
        cards=cards,
        emerging=[],
        coverage=Coverage(
            runs_expected=1,
            runs_seen=1,
            missing=[],
            incomplete=[],
            rejected_rows=0,
        ),
    )
    rel = f"briefings/{day.isoformat()}.json"
    briefing_path = tmp_path / rel
    briefing_path.parent.mkdir(parents=True, exist_ok=True)
    raw = briefing.model_dump_json().encode("utf-8")
    briefing_path.write_bytes(raw)
    manifest = Manifest(
        published={
            "date": day,
            "run_id": "run-123",
            "generated_at": "2026-12-03T00:00:00Z",
            "files": {rel: sha256(raw).hexdigest()},
        },
        last_success_at="2026-12-03T00:00:00Z",
        last_run={
            "run_id": "run-123",
            "date": day,
            "started_at": "2026-12-03T00:00:00Z",
            "finished_at": "2026-12-03T00:01:00Z",
            "outcome": "ok",
            "sources": {"active": 1, "complete": 1, "partial": 0, "failed": 0},
        },
    )
    (tmp_path / "manifest.json").write_text(
        manifest.model_dump_json(), encoding="utf-8"
    )
    if with_editorial:
        config_dir = tmp_path / "config"
        config_dir.mkdir(exist_ok=True)
        (config_dir / "merge_overrides.yaml").write_text("aliases: {}\n")
        publish_editorial(tmp_path, day, "run-123", preview=True, config=config_dir)


def test_build_discord_payload_with_editorial_and_stripped_citations(tmp_path):
    subprocess.run(
        [sys.executable, "-m", "radar", "run", "--no-llm", "--data", str(tmp_path)],
        check=True,
    )
    # Inject an editorial citation suffix to verify it is cleaned up for Discord.
    manifest = Manifest.model_validate_json((tmp_path / "manifest.json").read_bytes())
    day = manifest.published.date
    feed_path = tmp_path / f"editorial/feeds/{day.isoformat()}.json"
    feed_data = json.loads(feed_path.read_text(encoding="utf-8"))
    if feed_data["stories"]:
        feed_data["stories"][0]["what"]["text"] += " [f:abc#0, f:def#1]"
        feed_path.write_text(json.dumps(feed_data), encoding="utf-8")
        # Refresh editorial manifest hash so check_editorial accepts the edited feed.
        from hashlib import sha256

        em_path = tmp_path / "editorial/manifest.json"
        em_data = json.loads(em_path.read_text(encoding="utf-8"))
        em_data["files"][f"editorial/feeds/{day.isoformat()}.json"] = sha256(
            feed_path.read_bytes()
        ).hexdigest()
        em_path.write_text(json.dumps(em_data), encoding="utf-8")

    payload = build_discord_payload(
        tmp_path, page_url="https://example.github.io/AI-Radar"
    )
    assert payload is not None
    embeds = payload["embeds"]
    assert len(embeds) >= 2
    assert embeds[0]["url"] == "https://example.github.io/AI-Radar/"
    assert f"#archive/{day.isoformat()}" in embeds[0]["description"]
    assert "[f:abc#0" not in embeds[1]["description"]
    assert embeds[1]["url"].startswith("https://example.github.io/AI-Radar/#tech/")


def test_build_discord_payload_falls_back_to_top_five_unique_cards(tmp_path):
    cards = [
        _make_card("c1", "e1", tier="worth_watching", score=99),
        _make_card("c2", "e2", tier="must_know", score=80),
        _make_card("c3", "e2", tier="must_know", score=79),  # duplicate event_id
        _make_card("c4", "e3", tier="must_know", score=95),
        _make_card("c5", "e4", tier="worth_trying", score=92),
        _make_card("c6", "e5", tier="worth_trying", score=88),
        _make_card("c7", "e6", tier="worth_watching", score=70),
    ]
    _write_snapshot(tmp_path, cards, with_editorial=False)

    payload = build_discord_payload(
        tmp_path, page_url="https://example.github.io/AI-Radar/"
    )
    assert payload is not None
    embeds = payload["embeds"]
    assert len(embeds) == 6  # 1 header + 5 cards
    assert "전체 브리핑 7건 중 선별" in embeds[0]["description"]
    # Ordered by tier (must_know -> worth_trying -> worth_watching), then score desc.
    assert embeds[1]["title"].startswith("1. ")
    assert "c4" in embeds[1]["fields"][-1]["value"]
    assert "c2" in embeds[2]["fields"][-1]["value"]
    assert "c5" in embeds[3]["fields"][-1]["value"]
    assert "c6" in embeds[4]["fields"][-1]["value"]
    assert "c1" in embeds[5]["fields"][-1]["value"]


def test_build_discord_payload_handles_empty_cards(tmp_path):
    _write_snapshot(tmp_path, [], headline="조용한 날", with_editorial=True)
    payload = build_discord_payload(
        tmp_path, page_url="https://example.github.io/AI-Radar/"
    )
    assert payload is not None
    assert len(payload["embeds"]) == 1
    assert "오늘은 주목할 새 소식이 없어요." in payload["embeds"][0]["description"]
    assert (
        "https://example.github.io/AI-Radar/#explore"
        in payload["embeds"][0]["description"]
    )


def test_build_discord_payload_enforces_discord_total_char_limit(tmp_path):
    long_what = "가" * 900
    long_why = "나" * 900
    cards = [
        _make_card(
            f"c{i}",
            f"e{i}",
            title="제목 " + ("다" * 280),
            what=long_what,
            why=long_why,
        )
        for i in range(5)
    ]
    _write_snapshot(tmp_path, cards, with_editorial=False)

    payload = build_discord_payload(
        tmp_path, page_url="https://example.github.io/AI-Radar/"
    )
    assert payload is not None
    embeds = payload["embeds"]
    assert sum(_embed_chars(embed) for embed in embeds) <= MAX_EMBED_TOTAL_CHARS
    for embed in embeds:
        assert len(embed["title"]) <= 256
        assert len(embed["description"]) <= 4096


def test_notify_discord_skips_without_webhook(tmp_path):
    _write_snapshot(tmp_path, [_make_card("c1", "e1")])
    assert notify_discord(tmp_path, webhook_url="") == "skipped_no_webhook"


def test_send_discord_webhook_success_and_secret_safe_errors(monkeypatch):
    secret = "https://discord.com/api/webhooks/123456/secret-token-value"
    captured = {}

    class _Response:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["method"] = request.get_method()
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return _Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    status = send_discord_webhook(secret, {"embeds": [{"title": "hi"}]})
    assert status == 204
    assert captured["url"] == secret
    assert captured["method"] == "POST"
    assert captured["body"] == {"embeds": [{"title": "hi"}]}

    def failing_urlopen(request, timeout=0):
        raise urllib.error.HTTPError(secret, 400, "Bad Request", {}, io.BytesIO(b"bad"))

    monkeypatch.setattr("urllib.request.urlopen", failing_urlopen)
    with pytest.raises(RuntimeError) as exc_info:
        send_discord_webhook(secret, {"embeds": []})
    assert "400" in str(exc_info.value)
    assert "secret-token-value" not in str(exc_info.value)

    with pytest.raises(ValueError) as bad_url:
        send_discord_webhook("http://discord.com/api/webhooks/1/secret", {"embeds": []})
    assert "secret" not in str(bad_url.value)


def test_notify_discord_cli_dry_run_and_missing_webhook(tmp_path):
    _write_snapshot(tmp_path, [_make_card("c1", "e1")], with_editorial=True)
    dry = subprocess.run(
        [
            sys.executable,
            "-m",
            "radar",
            "notify-discord",
            "--data",
            str(tmp_path),
            "--page-url",
            "https://example.github.io/AI-Radar/",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    parsed = json.loads(dry.stdout)
    assert parsed["embeds"][0]["url"] == "https://example.github.io/AI-Radar/"

    env = {k: v for k, v in os.environ.items() if k != "DISCORD_WEBHOOK_URL"}
    skipped = subprocess.run(
        [
            sys.executable,
            "-m",
            "radar",
            "notify-discord",
            "--data",
            str(tmp_path),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "skipped_no_webhook" in skipped.stdout


def test_weekly_payload_fits_discord_limits(tmp_path, monkeypatch):
    long = "긴 문장 " * 400
    picks = [
        {
            "card_id": f"card_{index:016x}",
            "title": long,
            "reason": long[:200],
            "url": "https://example.com/" + "a" * 170,
            "delta_7d": 12345,
            "delta_days": 3,
            "hn_points": 999,
        }
        for index in range(5)
    ]
    edition = {
        "schema_version": "edition-weekly-1.0",
        "week": "2026-W50",
        "range_start": "2026-12-07",
        "range_end": "2026-12-13",
        "generated_at": "2026-12-14T00:00:00Z",
        "rising": picks,
        "discussed": picks,
        "digest": [
            {
                "product": f"owner/tool{index}",
                "card_ids": ["card_1"],
                "changes": ["변경"] * index,
            }
            for index in range(30)
        ],
        "fallback": True,
    }
    (tmp_path / "editorial/weekly").mkdir(parents=True)
    (tmp_path / "editorial/weekly/2026-W50.json").write_text(json.dumps(edition))
    (tmp_path / "editorial/manifest.json").write_text("{}")
    (tmp_path / "manifest.json").write_text(
        Manifest.model_validate_json(
            (ROOT / "data/manifest.json").read_bytes()
        ).model_dump_json()
    )
    checked = SimpleNamespace(files={"editorial/weekly/2026-W50.json": ""})
    monkeypatch.setattr("radar.discord.check_editorial", lambda *_: checked)

    payload = build_weekly_payload(tmp_path, "2026-W50", page_url="https://x.test")

    embeds = payload["embeds"]
    assert embeds[0]["title"] == "이번 주 AI Radar · 12/07–12/13"
    assert [embed["title"] for embed in embeds[1:]] == [
        "급상승 도구",
        "반응 큰 글",
        "제품별 변경",
    ]
    assert len(embeds) <= 10
    assert sum(map(_embed_chars, embeds)) <= MAX_EMBED_TOTAL_CHARS
    assert "별 +12,345 (3일)" in embeds[1]["fields"][0]["value"]
    assert embeds[3]["description"] == (
        "도구 30곳에서 변경 435건.\n"
        "많이 바뀐 곳: tool29 29 · tool28 28 · tool27 27\n"
        "[제품별 변경 전체 보기](https://x.test/#week/2026-W50)"
    )
    for embed in embeds:
        assert len(embed.get("description", "")) <= 4096
        for field in embed.get("fields", []):
            assert len(field["name"]) <= 256 and len(field["value"]) <= 1024

    edition["digest"] = []
    (tmp_path / "editorial/weekly/2026-W50.json").write_text(json.dumps(edition))
    without = build_weekly_payload(tmp_path, "2026-W50")["embeds"]
    assert "제품별 변경" not in [embed["title"] for embed in without]

    checked.files = {}
    assert build_weekly_payload(tmp_path, "2026-W50") is None
