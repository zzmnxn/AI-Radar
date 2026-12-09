import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def cli(tmp_path, *args, fail_stage=""):
    return subprocess.run(
        [sys.executable, "-m", "radar", *args, "--data", str(tmp_path)],
        cwd=ROOT,
        env=os.environ | {"RADAR_FAIL_STAGE": fail_stage},
        capture_output=True,
        text=True,
    )


def preview(tmp_path, *, fail_stage=""):
    return cli(tmp_path, "run", "--no-llm", fail_stage=fail_stage)


def test_no_llm_zero_model_calls(tmp_path):
    assert preview(tmp_path).returncode == 0
    manifest = json.loads((tmp_path / "editorial/manifest.json").read_bytes())
    assert "editorial/archive.json" in manifest["files"]
    assert any(path.startswith("editorial/tech/") for path in manifest["files"])
    archive = json.loads((tmp_path / "editorial/archive.json").read_bytes())
    for item in archive["items"]:
        detail = json.loads(
            (tmp_path / f"editorial/tech/{item['detail_key']}.json").read_bytes()
        )
        representative = next(
            article
            for article in detail["articles"]
            if article["card_id"] == item["representative_card_id"]
        )
        assert item["summary"] == detail["summary"]["text"]
        assert item["coverage_relation"] == representative["relation"]
    report = json.loads((ROOT / "out/run-log.json").read_bytes())["run"]
    assert report["calls"] == 0 and report["editorial"]["outcome"] == "ok"


@pytest.mark.parametrize(
    "damage,strict,code,lines",
    [
        ("none", True, 0, ("research: ok", "editorial: ok")),
        ("research", False, 1, ("research: invalid", "editorial: ok")),
        ("editorial", False, 0, ("research: ok", "editorial: invalid")),
        ("editorial", True, 1, ("research: ok", "editorial: invalid")),
        ("both", True, 1, ("research: invalid", "editorial: invalid")),
        ("absent", True, 0, ("research: ok", "editorial: not_published")),
    ],
)
def test_validate_data_status(tmp_path, damage, strict, code, lines):
    assert preview(tmp_path).returncode == 0
    if damage in {"research", "both"}:
        next((tmp_path / "index").glob("*.json")).write_text("secret-sentinel")
    if damage in {"editorial", "both"}:
        next((tmp_path / "editorial/tech").glob("*.json")).write_text("secret-sentinel")
    if damage == "absent":
        (tmp_path / "editorial/manifest.json").unlink()
    result = cli(tmp_path, "validate-data", *(["--strict"] if strict else []))
    assert result.returncode == code
    assert all(
        expected in actual
        for expected, actual in zip(lines, result.stdout.splitlines(), strict=True)
    )
    assert "secret-sentinel" not in result.stderr
    if damage in {"research", "editorial", "both"}:
        assert all(
            f"{field}=" in result.stderr
            for field in ("file", "field", "reason", "next")
        )


def test_editorial_only_retry(tmp_path):
    assert preview(tmp_path, fail_stage="editorial").returncode == 0
    research = (tmp_path / "manifest.json").read_bytes()
    assert not (tmp_path / "editorial/manifest.json").exists()
    assert preview(tmp_path).returncode == 0
    assert (tmp_path / "manifest.json").read_bytes() == research
    assert (tmp_path / "editorial/manifest.json").exists()
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0


def test_full_rebuild_no_dangling_history(tmp_path):
    assert preview(tmp_path).returncode == 0
    tech = tmp_path / "editorial/tech"
    (tech / "stale.json").write_text("{}")
    assert cli(tmp_path, "run", "--no-llm", "--force").returncode == 0
    assert not (tech / "stale.json").exists()
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0


def test_editorial_crash_then_research_then_recover(tmp_path):
    from radar.publish import transaction

    assert preview(tmp_path).returncode == 0
    tech = next((tmp_path / "editorial/tech").glob("*.json"))
    original = tech.read_bytes()
    code = """
import os
import sys
from pathlib import Path
from radar.publish import transaction

data, tech = map(Path, sys.argv[1:])
original = Path.replace
def interrupt(path, target):
    if Path(target) == data / "editorial/manifest.json":
        os._exit(91)
    return original(path, target)
with transaction(data, editorial=True) as stage:
    path = stage / tech
    path.parent.mkdir(parents=True)
    path.write_bytes(b"interrupted detail")
    (stage / "editorial/manifest.json").write_bytes(b"interrupted manifest")
    Path.replace = interrupt
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path), str(tech.relative_to(tmp_path))],
        cwd=ROOT,
    )
    assert result.returncode == 91 and tech.read_bytes() == b"interrupted detail"
    with transaction(tmp_path, write=False):
        assert tech.read_bytes() == b"interrupted detail"
    with transaction(tmp_path, write=False, editorial=True):
        assert tech.read_bytes() == original
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0


@pytest.mark.parametrize(
    ("remote_editorial", "history_only"), [(False, False), (True, False), (False, True)]
)
def test_commit_data_rebase_source_mismatch_drops_editorial(
    tmp_path, remote_editorial, history_only
):
    origin, local, remote = (tmp_path / name for name in ("origin", "local", "remote"))
    env = os.environ | {
        "PYTHONPATH": str(ROOT),
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.test",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.test",
    }

    def git(directory, *args):
        return subprocess.run(
            ["git", *args],
            cwd=directory,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    git(tmp_path, "clone", str(origin), str(local))
    data = local / "data"
    if history_only:
        previous = cli(
            data, "run", "--no-llm", "--date", "2025-01-01", fail_stage="editorial"
        )
        assert previous.returncode == 0
    assert preview(data, fail_stage="editorial").returncode == 0
    git(local, "add", "data/manifest.json", "data/briefings", "data/index")
    git(local, "commit", "-m", "Publish Research")
    git(local, "push", "origin", "main")
    git(tmp_path, "clone", str(origin), str(remote))

    assert preview(data).returncode == 0
    (data / "local-report.json").write_text("{}")
    if history_only:
        from hashlib import sha256

        path = "briefings/2025-01-01.json"
        past = remote / "data" / path
        past.write_bytes(past.read_bytes() + b"\n")
        manifest_path = remote / "data/manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["published"]["files"][path] = sha256(past.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
    else:
        result = cli(
            remote / "data",
            "run",
            "--no-llm",
            "--force",
            fail_stage="" if remote_editorial else "editorial",
        )
        assert result.returncode == 0
    if remote_editorial:
        git(remote, "add", "data/editorial")
    git(remote, "add", "data/manifest.json", "data/briefings", "data/index")
    git(remote, "commit", "-m", "Advance Research")
    git(remote, "push", "origin", "main")
    expected = git(remote, "show", "HEAD:data/manifest.json")

    # Test worktrees omit the ignored staging files normally covered by the repo.
    (local / ".gitignore").write_text(".staging/\n")
    result = subprocess.run(
        ["bash", str(ROOT / ".github/scripts/commit-data.sh")],
        cwd=local,
        env=env | {"DEFAULT_BRANCH": "main", "GITHUB_OUTPUT": str(tmp_path / "output")},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "editorial.source_mismatch" in result.stderr
    assert git(local, "show", "HEAD:data/manifest.json") == expected
    assert git(local, "show", "HEAD:data/local-report.json") == "{}"
    if remote_editorial:
        assert git(local, "show", "HEAD:data/editorial/manifest.json") == git(
            remote, "show", "HEAD:data/editorial/manifest.json"
        )
    else:
        assert not (data / "editorial/manifest.json").exists()


def test_history_changes_rebuild_an_unchanged_latest_briefing(tmp_path):
    from hashlib import sha256

    from radar.editorial.build import publish_editorial
    from radar.models import Manifest

    assert preview(tmp_path).returncode == 0
    root = json.loads((tmp_path / "manifest.json").read_bytes())
    research = Manifest.model_validate(root).published
    manifest_path = tmp_path / "editorial/manifest.json"
    before = json.loads(manifest_path.read_bytes())
    historical = json.loads((tmp_path / f"briefings/{research.date}.json").read_bytes())
    historical["date"] = "2000-01-01"
    historical["cards"][0]["card_id"] = "card_historical_fixture"
    history_path = "briefings/2000-01-01.json"
    payload = json.dumps(historical).encode()
    (tmp_path / history_path).write_bytes(payload)
    root["published"]["files"][history_path] = sha256(payload).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps(root))

    assert cli(tmp_path, "validate-data", "--strict").returncode == 1
    assert (
        publish_editorial(
            tmp_path,
            research.date,
            research.run_id,
            preview=True,
            config=ROOT / "config",
        )
        == "ok"
    )
    after = json.loads(manifest_path.read_bytes())
    assert before["source_sha256"] == after["source_sha256"]
    assert before["source_history_sha256"] != after["source_history_sha256"]
    archive = json.loads((tmp_path / "editorial/archive.json").read_bytes())
    assert any(
        row["representative_card_id"] == "card_historical_fixture"
        for row in archive["items"]
    )
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0


def test_baseline_feed_marks_fallback_and_survives_next_run(tmp_path):
    first = cli(tmp_path, "run", "--no-llm", "--date", "2026-12-07")
    assert first.returncode == 0, first.stderr
    key = "editorial/feeds/2026-12-07.json"
    old = (tmp_path / key).read_bytes()
    feed = json.loads(old)
    assert feed["fallback"] is True
    assert feed["tiers"] and feed["stories"]
    assert all(story["why_source"] == "rule" for story in feed["stories"])

    second = cli(tmp_path, "run", "--no-llm", "--date", "2026-12-08")
    assert second.returncode == 0, second.stderr
    assert (tmp_path / key).read_bytes() == old
    manifest = json.loads((tmp_path / "editorial/manifest.json").read_bytes())
    assert key in manifest["files"]
    assert manifest["published_date"] == "2026-12-08"
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0


def test_baseline_publish_keeps_lane_files_and_records_only_today(tmp_path):
    from hashlib import sha256

    assert cli(tmp_path, "run", "--no-llm", "--date", "2026-12-07").returncode == 0
    manifest_path = tmp_path / "editorial/manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    weekly = "editorial/weekly/2026-W49.json"
    body = json.dumps(
        {
            "schema_version": "edition-weekly-1.0",
            "week": "2026-W49",
            "range_start": "2026-11-30",
            "range_end": "2026-12-06",
            "generated_at": "2026-12-07T00:00:00Z",
            "rising": [],
            "discussed": [],
            "digest": [],
            "fallback": True,
        }
    ).encode()
    (tmp_path / weekly).parent.mkdir(parents=True)
    (tmp_path / weekly).write_bytes(body)
    manifest["files"][weekly] = sha256(body).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0

    assert cli(tmp_path, "run", "--no-llm", "--date", "2026-12-08").returncode == 0
    manifest = json.loads(manifest_path.read_bytes())
    assert (tmp_path / weekly).read_bytes() == body and weekly in manifest["files"]
    assert "editorial/exposure.json" in manifest["files"]
    ledger = json.loads((tmp_path / "editorial/exposure.json").read_bytes())
    editions = {
        (entry["edition"], entry["section"])
        for entries in ledger["items"].values()
        for entry in entries
    }
    assert ("2026-12-07", "today") in editions  # carried across the next run
    for day in ("2026-12-07", "2026-12-08"):
        feed = json.loads((tmp_path / f"editorial/feeds/{day}.json").read_bytes())
        shown = [
            entry
            for entries in ledger["items"].values()
            for entry in entries
            if entry["edition"] == day and entry["section"] == "today"
        ]
        assert len(shown) == len(feed["stories"])  # the rest list is not recorded
    assert cli(tmp_path, "validate-data", "--strict").returncode == 0
