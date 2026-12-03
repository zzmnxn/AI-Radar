import json
import os
import shutil
from contextlib import contextmanager
from fcntl import LOCK_EX, flock
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

from .storage import write_json_atomic

MANIFEST = Path("manifest.json")
EDITORIAL_MANIFEST = Path("editorial/manifest.json")
EDITORIAL_MANAGED = ("editorial",)
BUDGET = Path("state/llm-budget.json")
JOURNAL = "transaction.json"
MANAGED = ("briefings", "index", "runs", "state")


class SnapshotConflict(RuntimeError):
    pass


class StageFailure(RuntimeError):
    pass


def injection(stage):
    if os.environ.get("RADAR_FAIL_STAGE") == stage:
        raise StageFailure(stage)


def _contents(path):
    return path.read_bytes() if path.is_file() else None


def _files(data, managed=MANAGED, manifest=MANIFEST):
    return {
        path.relative_to(data)
        for name in managed
        for path in (data / name).rglob("*")
        if path.is_file()
        and ".staging" not in path.relative_to(data).parts
        and path.relative_to(data) not in {BUDGET, manifest}
    }


def _recover(data, journal, managed=MANAGED, manifest=MANIFEST):
    if not journal.exists():
        return
    try:
        record = json.loads(journal.read_bytes())
        name = record["work"]
        paths = [Path(value) for value in record["paths"]]
        manifest_hash = record["manifest_hash"]
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid publish recovery journal") from error
    if (
        not isinstance(name, str)
        or not name.startswith("run-")
        or Path(name).name != name
        or any(
            not path.parts
            or path.parts[0] not in managed
            or ".." in path.parts
            or path in {BUDGET, manifest}
            for path in paths
        )
    ):
        raise ValueError("Invalid publish recovery journal")
    work = journal.parent / name
    current = _contents(data / manifest)
    if current is None or sha256(current).hexdigest() != manifest_hash:
        for name in paths:
            destination = data / name
            backup = work / "previous" / name
            if backup.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                restored = work / "restore"
                shutil.copyfile(backup, restored)
                restored.replace(destination)
            else:
                destination.unlink(missing_ok=True)
    journal.unlink()
    shutil.rmtree(work, ignore_errors=True)


def _commit(data, stage, journal, original, managed, manifest_path):
    if _contents(data / manifest_path) != original:
        raise SnapshotConflict("Manifest changed during run")
    manifest = (stage / manifest_path).read_bytes()
    paths = sorted(
        path
        for path in _files(data, managed, manifest_path)
        | _files(stage, managed, manifest_path)
        if _contents(data / path) != _contents(stage / path)
    )
    if not paths and manifest == original:
        return
    if paths and manifest == original and manifest_path == EDITORIAL_MANIFEST:
        raise SnapshotConflict("Editorial payload changed without a new manifest")
    work = stage.parent
    for name in paths:
        source = data / name
        if source.is_file():
            backup = work / "previous" / name
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, backup)
    write_json_atomic(
        journal,
        {
            "work": work.name,
            "paths": [str(path) for path in paths],
            "manifest_hash": sha256(manifest).hexdigest(),
        },
    )
    try:
        for name in paths:
            source, target = stage / name, data / name
            if source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                source.replace(target)
            else:
                target.unlink(missing_ok=True)
        if _contents(data / manifest_path) != original:
            raise SnapshotConflict("Manifest changed during publish")
        (data / manifest_path).parent.mkdir(parents=True, exist_ok=True)
        (stage / manifest_path).replace(data / manifest_path)
    finally:
        _recover(data, journal, managed, manifest_path)


def reset_stage(data, stage, managed=MANAGED, manifest=MANIFEST):
    for name in managed:
        shutil.rmtree(stage / name, ignore_errors=True)
    for path in _files(data, managed, manifest):
        destination = stage / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(data / path, destination)


@contextmanager
def transaction(data, *, write=True, editorial=False):
    staging = data / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    manifest = EDITORIAL_MANIFEST if editorial else MANIFEST
    managed = EDITORIAL_MANAGED if editorial else MANAGED
    work_root = staging / "editorial" if editorial else staging
    with (staging / "publish.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        work_root.mkdir(exist_ok=True)
        journal = work_root / JOURNAL
        _recover(data, journal, managed, manifest)
        for abandoned in work_root.glob("run-*"):
            if abandoned.is_dir() and not abandoned.is_symlink():
                shutil.rmtree(abandoned, ignore_errors=True)
        if not write:
            yield data
            return
        original = _contents(data / manifest)
        work = Path(mkdtemp(prefix="run-", dir=work_root))
        stage = work / "data"
        stage.mkdir()
        try:
            # The Editorial builder replaces its public set on every publication.
            if not editorial:
                reset_stage(data, stage)
                if original is not None:
                    (stage / manifest).write_bytes(original)
            yield stage
            if not editorial or (stage / manifest).exists():
                _commit(data, stage, journal, original, managed, manifest)
        finally:
            if not journal.exists():
                shutil.rmtree(work, ignore_errors=True)
