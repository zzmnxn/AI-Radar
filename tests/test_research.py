import json
from datetime import date, datetime
from pathlib import Path

from radar.research import load_batch, parse_batch

FIXTURE = Path(__file__).parent / "fixtures/research/2026-11-27.jsonl"


def rows():
    out = [
        json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()
    ]
    for row in out:
        row["received_at"] = datetime.fromisoformat(row["received_at"])
    return out


def run(batch, agent, slot):
    return next(r for r in batch.runs if (r.agent, r.slot) == (agent, slot))


def test_parses_observed_rows():
    batch = parse_batch(rows(), date(2026, 11, 27))
    assert len(batch.findings) == 6
    assert not batch.rejected
    claude = next(f for f in batch.findings if f.entry_key == "f:d22e496a")
    assert (claude.agent, claude.slot) == ("claude_scheduled", "A")
    assert claude.finding.claims[0].quote is None


def test_expects_six_runs_and_reports_missing():
    batch = parse_batch(rows(), date(2026, 11, 27))
    assert len(batch.runs) == 6
    assert [(r.agent, r.slot) for r in batch.runs if r.missing] == [
        ("chatgpt_scheduled", "C"),
        ("claude_scheduled", "B"),
        ("claude_scheduled", "C"),
    ]


def test_completion_marker_is_not_trusted():
    batch = parse_batch(rows(), date(2026, 11, 27))
    gpt_b = run(batch, "chatgpt_scheduled", "B")
    assert (gpt_b.claimed_count, gpt_b.actual_count, gpt_b.late_rows) == (5, 1, 1)
    assert not gpt_b.incomplete
    assert any("chatgpt_scheduled:B" in w for w in batch.warnings)
    assert run(batch, "claude_scheduled", "A").incomplete


def test_bad_rows_are_rejected_and_others_kept():
    data = rows()
    del data[0]["payload"]["why"]
    data[1]["payload"]["original_url"] = "javascript:alert(1)"
    data[2]["payload"]["schema_version"] = "other"
    batch = parse_batch(data, date(2026, 11, 27))
    assert len(batch.findings) == 3
    assert [r.entry_key for r in batch.rejected] == [
        "f:70c66d1c",
        "f:b4d25e9a",
        "f:690f28e4",
    ]
    assert "why" in batch.rejected[0].reason
    assert run(batch, "chatgpt_scheduled", "A").actual_count == 3


def test_long_quote_is_cut_and_marked():
    data = rows()
    data[0]["payload"]["claims"][0]["quote"] = "a" * 250
    claim = parse_batch(data, date(2026, 11, 27)).findings[0].finding.claims[0]
    assert len(claim.quote) == 200 and claim.quote_truncated


def test_load_batch_selects_one_batch_date():
    class Db:
        def execute(self, sql, params):
            self.params = params
            self.sql = sql
            return self

        def fetchall(self):
            return [
                tuple(
                    r[k]
                    for k in (
                        "run_id",
                        "entry_key",
                        "agent",
                        "slot",
                        "entry_type",
                        "payload",
                        "received_at",
                    )
                )
                for r in rows()
            ]

    db = Db()
    batch = load_batch(db, date(2026, 11, 27))
    assert db.params == ("2026-11-27",)
    assert "radar_research_landing" in db.sql
    assert len(batch.findings) == 6


def test_finding_reads_legacy_string_explanation():
    data = rows()
    data[0]["payload"]["detailed_explanation"] = "이전 메모 형식"
    data[1]["payload"]["detailed_explanation"] = {
        "what_is": "로컬 검색 도구",
        "limits": "확인 안 됨",
    }

    batch = parse_batch(data, date(2026, 11, 27))
    parsed = {row.entry_key: row.finding for row in batch.findings}
    assert parsed[data[0]["entry_key"]].detailed_explanation == "이전 메모 형식"
    structured = parsed[data[1]["entry_key"]].detailed_explanation
    assert structured.what_is == "로컬 검색 도구"
    assert structured.limits == "확인 안 됨"
