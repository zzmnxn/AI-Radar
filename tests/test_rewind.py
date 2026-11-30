from datetime import timedelta

import pytest

from radar.rewind import rewind
from radar.slice import validate_snapshot

from test_research_slice import NOW, briefing, run

DAY = timedelta(days=1)


def test_rewind_drops_later_publications_so_they_can_be_rebuilt(tmp_path):
    first = run(tmp_path)
    run(tmp_path, NOW + DAY)
    run(tmp_path, NOW + 2 * DAY)
    since = first.published.date + DAY

    rewind(tmp_path, since)

    manifest = validate_snapshot(tmp_path, references=True)
    assert manifest.published.date == first.published.date
    assert manifest.published.run_id == first.published.run_id
    assert sorted(manifest.published.files) == [
        f"briefings/{first.published.date}.json",
        f"index/{first.published.date.year}.json",
    ]
    assert not (tmp_path / f"briefings/{since}.json").exists()
    for name in ("research", "research_trends"):
        assert all(
            path.stem < since.isoformat()
            for path in (tmp_path / "state" / name).glob("*.json")
        )
    # Rebuilt days see only what was shown before them.
    rebuilt = run(tmp_path, NOW + DAY)
    assert rebuilt.published.date == since
    assert len(briefing(tmp_path, first).cards) == 1


def test_rewind_refuses_to_leave_nothing_published(tmp_path):
    first = run(tmp_path)
    with pytest.raises(ValueError):
        rewind(tmp_path, first.published.date)
    assert validate_snapshot(tmp_path).published == first.published
