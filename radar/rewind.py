"""Drop publications from a date on, so those days can be rebuilt in order."""

from datetime import date
from hashlib import sha256

from .assemble import briefing_path
from .models import Manifest, PublishedSnapshot, YearIndex, load_briefing
from .prune import SHOWN
from .publish import transaction
from .slice import validate_snapshot
from .storage import write_json_atomic


def rewind(data, since: date):
    with transaction(data) as stage:
        manifest = validate_snapshot(stage)
        files = dict(manifest.published.files)
        days = sorted(
            date.fromisoformat(name[len("briefings/") : -len(".json")])
            for name in files
            if name.startswith("briefings/")
        )
        kept = [day for day in days if day < since]
        if not kept:
            raise ValueError("Rewinding would leave no published briefing")
        for day in days[len(kept) :]:
            del files[briefing_path(day)]
            (stage / briefing_path(day)).unlink()
        for name in [name for name in files if name.startswith("index/")]:
            rows = {
                key: row
                for key, row in YearIndex.model_validate_json(
                    (stage / name).read_bytes()
                ).root.items()
                if key < since.isoformat()
            }
            if not rows:
                del files[name]
                (stage / name).unlink()
                continue
            write_json_atomic(stage / name, YearIndex(rows).model_dump(mode="json"))
            files[name] = sha256((stage / name).read_bytes()).hexdigest()
        shown = stage / "state/shown.json"
        if shown.is_file():
            rows = SHOWN.validate_json(shown.read_bytes())
            rows = [row for row in rows if row.date < since.isoformat()]
            write_json_atomic(shown, SHOWN.dump_python(rows, mode="json"))
        for folder in ("research", "research_trends"):
            for path in (stage / "state" / folder).glob("????-??-??.json"):
                if date.fromisoformat(path.stem) >= since:
                    path.unlink()
        latest = load_briefing((stage / briefing_path(kept[-1])).read_bytes())
        updated = Manifest(
            published=PublishedSnapshot(
                date=latest.date,
                run_id=latest.run_id,
                generated_at=latest.generated_at,
                files=files,
            ),
            last_success_at=latest.generated_at,
            last_run=manifest.last_run,
        )
        write_json_atomic(stage / "manifest.json", updated.model_dump(mode="json"))
        validate_snapshot(stage, references=True)
