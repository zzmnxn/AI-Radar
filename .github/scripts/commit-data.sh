#!/usr/bin/env bash
set -euo pipefail

branch="${DEFAULT_BRANCH:?Missing default branch}"
git check-ref-format --branch "$branch" >/dev/null
restore_editorial() {
  if [[ -n "$(git ls-files -- data/editorial)" ||
        -n "$(git ls-tree FETCH_HEAD -- data/editorial)" ]]; then
    git restore --source=FETCH_HEAD --staged --worktree -- data/editorial
  fi
}

editorial_matches_research() {
  python - <<'PYTHON'
import json
from pathlib import Path

from radar.editorial.models import research_history_sha256
from radar.models import PublishedSnapshot

data = Path("data")
editorial_path = data / "editorial/manifest.json"
if not editorial_path.exists():
    raise SystemExit(0)
try:
    editorial = json.loads(editorial_path.read_bytes())
    research = json.loads((data / "manifest.json").read_bytes())["published"]
    day = editorial["published_date"]
    matches = (
        (editorial.get("source_history_sha256") is None
         or editorial["source_history_sha256"] == research_history_sha256(
             PublishedSnapshot.model_validate(research)))
        and day == research["date"]
        and editorial["source_run_id"] == research["run_id"]
        and editorial["source_sha256"] == research["files"][f"briefings/{day}.json"]
    )
except (OSError, ValueError, KeyError, TypeError):
    matches = False
raise SystemExit(0 if matches else 1)
PYTHON
}

record_source_mismatch() {
  echo "editorial.source_mismatch file=editorial/manifest.json field=source_sha256 reason=research_changed next=retry_editorial" >&2
  python - <<'PYTHON'
import json
from pathlib import Path

from radar.storage import write_json_atomic

path = Path("out/run-log.json")
try:
    if path.is_file():
        log = json.loads(path.read_bytes())
        log["run"]["editorial"] = {"outcome": "discarded", "code": "editorial.source_mismatch"}
        write_json_atomic(path, log)
except (OSError, ValueError, KeyError, TypeError):
    pass
PYTHON
}

git add -A -- data/

if git diff --cached --quiet; then
  printf 'head_sha=%s\n' "$(git rev-parse HEAD)" >> "$GITHUB_OUTPUT"
  exit 0
fi

export GIT_AUTHOR_NAME=github-actions
export GIT_AUTHOR_EMAIL=41898282+github-actions[bot]@users.noreply.github.com
export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME"
export GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
git commit -m "Publish AI Radar snapshot"
pushed_commit=1
if ! git push origin "HEAD:refs/heads/$branch"; then
  git fetch origin "refs/heads/$branch"
  if ! git rebase FETCH_HEAD; then
    conflicts="$(git diff --name-only --diff-filter=U)"
    if [[ -z "$conflicts" ]] || grep -qv '^data/editorial/' <<< "$conflicts"; then
      git rebase --abort
      exit 1
    fi
    restore_editorial
    if git diff --cached --quiet; then
      git rebase --skip
    else
      GIT_EDITOR=true git rebase --continue
    fi
    record_source_mismatch
  fi
  if ! editorial_matches_research; then
    restore_editorial
    if ! git diff --cached --quiet; then
      if git diff --cached --quiet FETCH_HEAD; then
        git reset --soft FETCH_HEAD
      else
        git commit --amend --no-edit
      fi
      record_source_mismatch
    fi
  fi
  if [[ "$(git rev-parse HEAD)" == "$(git rev-parse FETCH_HEAD)" ]]; then
    pushed_commit=0
  fi
  python -m radar validate-data
  git push origin "HEAD:refs/heads/$branch"
fi

sha="$(git rev-parse HEAD)"
printf 'head_sha=%s\n' "$sha" >> "$GITHUB_OUTPUT"
if [[ "$pushed_commit" == 1 ]]; then
  printf 'commit_sha=%s\n' "$sha" >> "$GITHUB_OUTPUT"
fi
