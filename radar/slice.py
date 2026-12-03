from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .assemble import briefing_path, update_index
from .models import (
    AnalysisRecord,
    BriefingV2,
    EventRecord,
    Manifest,
    PublishedSnapshot,
    YearIndex,
    load_briefing,
)
from .select import SHOWN_DAYS, shown_rows
from .storage import write_json_atomic


def load_events(data: Path) -> list[EventRecord]:
    current = []
    for path in sorted((data / "state/events").glob("*.jsonl")):
        with path.open(encoding="utf-8") as stream:
            current.extend(
                EventRecord.model_validate_json(line) for line in stream if line.strip()
            )
    return current


def validate_snapshot(data: Path, *, references=False) -> Manifest:
    manifest = Manifest.model_validate_json((data / "manifest.json").read_bytes())
    recent_cards = []
    if manifest.published:
        snapshot = manifest.published
        expected_path = briefing_path(snapshot.date)
        if expected_path not in snapshot.files:
            raise ValueError("Missing current briefing")
        for name, digest in snapshot.files.items():
            if name.startswith("briefings/"):
                day = date.fromisoformat(Path(name).stem)
                if name != briefing_path(day) or day > snapshot.date:
                    raise ValueError("Unexpected briefing path")
                contents = (data / name).read_bytes()
                if sha256(contents).hexdigest() != digest:
                    raise ValueError("Briefing hash mismatch")
                briefing = load_briefing(contents)
                if briefing.date != day or (
                    day == snapshot.date
                    and (briefing.run_id, briefing.generated_at)
                    != (snapshot.run_id, snapshot.generated_at)
                ):
                    raise ValueError("Briefing metadata differs from the manifest")
                # Analysis records back only v1 cards; v2 cards carry claims.
                if (
                    references
                    and not isinstance(briefing, BriefingV2)
                    and day >= snapshot.date - timedelta(days=SHOWN_DAYS)
                ):
                    recent_cards.extend(briefing.cards)
            elif name.startswith("index/"):
                year = Path(name).stem
                if (
                    len(year) != 4
                    or not year.isascii()
                    or not year.isdecimal()
                    or name != f"index/{year}.json"
                ):
                    raise ValueError("Unexpected index path")
                contents = (data / name).read_bytes()
                if sha256(contents).hexdigest() != digest:
                    raise ValueError("Index hash mismatch")
                for key, entry in YearIndex.model_validate_json(contents).root.items():
                    day = date.fromisoformat(key)
                    if (
                        key != day.isoformat()
                        or key[:4] != year
                        or entry.path != briefing_path(day)
                        or entry.path not in snapshot.files
                    ):
                        raise ValueError(
                            "Index entry does not reference a published briefing"
                        )
            else:
                raise ValueError("Unexpected snapshot path")
    if recent_cards:
        wanted = {card.analysis_id for card in recent_cards}
        records = {}
        for path in sorted((data / "state/analyses").glob("*.jsonl")):
            for line in path.read_bytes().splitlines():
                if line.strip():
                    record = AnalysisRecord.model_validate_json(line)
                    if record.analysis_id in wanted:
                        records[record.analysis_id] = record
        events = {event.event_id: event for event in load_events(data)}
        for card in recent_cards:
            record = records.get(card.analysis_id)
            event = events.get(card.event_id)
            if (
                record is None
                or record.verdict == "rejected"
                or (record.event_id, record.revision) != (card.event_id, card.revision)
                or event is None
                or not any(
                    revision.revision == card.revision
                    for revision in event.revision_history
                )
            ):
                raise ValueError(f"Broken briefing reference: {card.card_id}")
    return manifest


def _publish_archive(data, published, briefing, shown, commit):
    files = dict(published.files) if published else {}
    indexes = {}
    existing_indexes = [name for name in files if name.startswith("index/")]
    if published and not existing_indexes:
        # Seed the index from the previous layout, where the manifest only
        # referenced the latest briefing.
        for path in sorted((data / "briefings").glob("????-??-??.json")):
            day = date.fromisoformat(path.stem)
            if day > published.date:
                continue
            contents = path.read_bytes()
            past = load_briefing(contents)
            if past.date != day:
                raise ValueError("Archive date does not match its path")
            name = f"index/{day.year:04}.json"
            indexes[name] = update_index(indexes.get(name, {}), past)
            files[briefing_path(day)] = sha256(contents).hexdigest()

    current_index = f"index/{briefing.date.year:04}.json"
    for name in existing_indexes:
        rows = YearIndex.model_validate_json((data / name).read_bytes()).root
        missing = [
            entry for entry in rows.values() if "titles" not in entry.model_fields_set
        ]
        for entry in missing:
            past = load_briefing((data / entry.path).read_bytes())
            rows = update_index(rows, past)
        if missing or name == current_index:
            indexes[name] = rows
    indexes[current_index] = update_index(indexes.get(current_index, {}), briefing)
    relative = briefing_path(briefing.date)
    with TemporaryDirectory(dir=data / ".staging") as work:
        stage = Path(work)
        write_json_atomic(stage / relative, briefing.model_dump(mode="json"))
        load_briefing((stage / relative).read_bytes())
        for name, rows in indexes.items():
            write_json_atomic(stage / name, YearIndex(rows).model_dump(mode="json"))
            YearIndex.model_validate_json((stage / name).read_bytes())
        shown_name = "state/shown.json"
        cutoff = (briefing.date - timedelta(days=SHOWN_DAYS)).isoformat()
        recent = [row for row in shown if row["date"] > cutoff]
        write_json_atomic(stage / shown_name, [*recent, *shown_rows(briefing)])
        for name in (relative, *indexes):
            files[name] = sha256((stage / name).read_bytes()).hexdigest()
        snapshot = PublishedSnapshot(
            date=briefing.date,
            run_id=briefing.run_id,
            generated_at=briefing.generated_at,
            files=files,
        )
        moved = []
        try:
            for name in (relative, *indexes, shown_name):
                destination = data / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                backup = stage / "previous" / name if destination.exists() else None
                if backup:
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    backup.write_bytes(destination.read_bytes())
                (stage / name).replace(destination)
                moved.append((destination, backup))
            return commit(snapshot)
        except Exception:
            for destination, backup in reversed(moved):
                if backup:
                    backup.replace(destination)
                else:
                    destination.unlink()
            raise
