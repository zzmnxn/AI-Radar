from datetime import date
from hashlib import sha256

from radar.editorial.exposure import (
    EXPOSURE_PATH,
    ExposureV1,
    blocked,
    carry_forward,
    record,
)

DAY = date(2026, 12, 20)


def ledger(*rows):
    result = ExposureV1(schema_version="exposure-1.0", items={})
    for lane, edition, day, items in rows:
        result = record(result, lane=lane, edition=edition, day=day, items=items)
    return result


def test_blocks_within_30_days_any_lane():
    book = ledger(("weekly", "2026-W48", date(2026, 11, 23), [("e1", "rising", 1)]))
    assert blocked(book, "e1", DAY, 1)
    assert not blocked(book, "e2", DAY, 1)
    assert not blocked(book, "e1", date(2026, 12, 24), 1)  # 31 days later


def test_new_revision_allowed():
    book = ledger(("daily", "2026-12-19", date(2026, 12, 19), [("e1", "today", 1)]))
    assert blocked(book, "e1", DAY, 1)
    assert not blocked(book, "e1", DAY, 2)


def test_rising_reappear_allowed():
    book = ledger(("daily", "2026-12-19", date(2026, 12, 19), [("e1", "today", 1)]))
    assert not blocked(book, "e1", DAY, 1, rising_signal=True)


def test_rerun_replaces_the_same_edition_and_prunes_old_entries():
    book = ledger(
        ("daily", "2026-11-01", date(2026, 11, 1), [("old", "today", 1)]),
        ("daily", "2026-12-20", DAY, [("e1", "today", 1), ("e2", "today", 1)]),
        ("daily", "2026-12-20", DAY, [("e3", "action_needed", 1)]),
    )
    assert set(book.items) == {"e3"}
    assert book.items["e3"][0].section == "action_needed"


def test_carry_forward_copies_only_matching_lane_files(tmp_path):
    data, stage = tmp_path / "data", tmp_path / "stage"
    files = {}
    for path, body in (
        (EXPOSURE_PATH, b"{}"),
        ("editorial/weekly/2026-W50.json", b"{}"),
        ("editorial/feeds/2026-12-19.json", b"{}"),
        ("editorial/monthly/2026-11.json", b"{}"),
    ):
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_bytes(body)
        files[path] = sha256(body).hexdigest()
    files["editorial/monthly/2026-11.json"] = "0" * 64  # changed on disk

    copied = carry_forward(data, stage, files)
    assert set(copied) == {EXPOSURE_PATH, "editorial/weekly/2026-W50.json"}
    assert (stage / EXPOSURE_PATH).read_bytes() == b"{}"
    assert not (stage / "editorial/feeds/2026-12-19.json").exists()
