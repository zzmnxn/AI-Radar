import json
from datetime import datetime, timezone

import pytest

from radar.slice import validate_snapshot

NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)


def test_validate_snapshot_rejects_modified_data(tmp_path):
    path = tmp_path / "briefings" / "2026-11-18.json"
    path.parent.mkdir()
    path.write_text("{}")
    manifest = {
        "published": {
            "date": "2026-11-18",
            "run_id": "run",
            "generated_at": NOW.isoformat(),
            "files": {"briefings/2026-11-18.json": "0" * 64},
        },
        "last_run": {
            "run_id": "run",
            "date": "2026-11-18",
            "started_at": NOW.isoformat(),
            "finished_at": NOW.isoformat(),
            "outcome": "ok",
            "sources": {"active": 1, "complete": 1, "partial": 0, "failed": 0},
        },
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="hash mismatch"):
        validate_snapshot(tmp_path)


