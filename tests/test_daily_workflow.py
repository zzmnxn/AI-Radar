import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/daily.yml"


@pytest.mark.parametrize(
    ("event", "hour", "publish"),
    [
        ("schedule", "00", "false"),  # 2026-12-16: a late backup beat the research
        ("schedule", "04", "false"),
        ("schedule", "05", "true"),
        ("schedule", "09", "true"),
        ("schedule", "23", "true"),
        ("workflow_dispatch", "00", "true"),
    ],
)
def test_scheduled_runs_wait_for_the_research_window(tmp_path, event, hour, publish):
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    assert jobs["pipeline"]["needs"] == "gate"
    assert "needs.gate.outputs.publish == 'true'" in jobs["pipeline"]["if"]
    clock = tmp_path / "date"
    clock.write_text(f'#!/bin/sh\n[ "$TZ" = KST-9 ] && echo {hour}\n')
    clock.chmod(0o755)
    output = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", jobs["gate"]["steps"][0]["run"]],
        check=True,
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "EVENT": event,
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        },
    )
    assert output.read_text() == f"publish={publish}\n"


def test_weekly_notification_follows_a_new_committed_edition():
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    steps = {s.get("name"): s for job in jobs.values() for s in job.get("steps", [])}
    assert steps["Publish lane editions"]["id"] == "lanes"
    assert jobs["pipeline"]["outputs"]["week"] == "${{ steps.lanes.outputs.week }}"

    daily = steps["Notify Discord"]["if"]
    weekly = steps["Notify Discord of the weekly edition"]
    for clause in (
        "steps.deployment.outcome == 'success'",
        "needs.pipeline.outputs.commit_sha != ''",
        "needs.pipeline.outputs.week != ''",
        "(github.event_name != 'workflow_dispatch' || inputs.notify)",
    ):
        assert clause in weekly["if"]
    # A redeploy publishes no edition, so it must not announce one again.
    assert "deploy_only" not in weekly["if"]
    assert weekly["run"] == 'python -m radar notify-discord --week "$WEEK"'
    assert weekly["continue-on-error"] is True
    # A retry that only adds the weekly edition does not resend today's cards.
    assert (
        "!(needs.pipeline.outputs.week != '' && "
        "needs.pipeline.outputs.data_outcome != 'ok')"
    ) in daily
