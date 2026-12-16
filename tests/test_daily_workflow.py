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
