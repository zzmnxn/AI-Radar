import argparse
import os
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from .collect import collect, load_sources
from .deduplicate import load_merge_config, record_events
from .demo import demo_research
from .editorial.build import check_editorial, publish_editorial
from .editorial.models import (
    EditorialArchiveV1,
    EditorialFeedV1,
    EditorialManifestV1,
    EditorialRelationV1,
    EditorialTechV1,
)
from .enrich import enrich
from .health import collect_with_health
from .llm import ModelConfig, OpenAIEvaluator
from .models import (
    AnalysisRecord,
    Briefing,
    BriefingV2,
    Card,
    EvalResult,
    EventRecord,
    LastRun,
    Manifest,
    RawItem,
    SourceCounts,
    YearIndex,
    load_briefing,
)
from .prune import RETENTION_DAYS, prune
from .publish import (
    EDITORIAL_MANIFEST,
    SnapshotConflict,
    StageFailure,
    injection,
    reset_stage,
    transaction,
)
from .research_select import load_research_settings
from .research_slice import run_research
from .slice import validate_snapshot
from .storage import upsert_jsonl, write_json_atomic

SCHEMAS = {
    "analysis-record": AnalysisRecord,
    "briefing": Briefing,
    "briefing-v2": BriefingV2,
    "card": Card,
    "editorial-archive": EditorialArchiveV1,
    "editorial-feed": EditorialFeedV1,
    "editorial-manifest": EditorialManifestV1,
    "editorial-relation": EditorialRelationV1,
    "editorial-tech": EditorialTechV1,
    "eval-result": EvalResult,
    "event-record": EventRecord,
    "manifest": Manifest,
    "raw-item": RawItem,
    "year-index": YearIndex,
}


def _collect_events(
    sources, now, data, config_path, *, enter=None, details=None, concepts=None
):
    cfg = load_merge_config(config_path)
    grouped = None

    def save_events(results):
        nonlocal grouped
        if details is not None:
            details.extend(results)
        if enter:
            enter("group")
        grouped = record_events(
            (item for result in results for item in result.items),
            data,
            cfg,
            now=now,
            orgs={source.id: source.org for source in sources},
            trust={source.id: source.trust for source in sources},
            active_sources=len(sources),
            before_trends=(lambda: enter("tag")) if enter else None,
            concepts=concepts,
        )

    from . import ingest_store

    remote = os.environ.get("RADAR_INGEST_BACKEND") == "postgres"
    if remote:
        with ingest_store.connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            if (
                not db.execute("SELECT EXISTS(SELECT 1 FROM ingest_event)").fetchone()[
                    0
                ]
                and ingest_store.inventory(data)["events"]
            ):
                raise ValueError("Import existing events before remote collection")
            ingest_store.export_state(db, data)
            expected = ingest_store.health(data)
    results = collect_with_health(
        sources, now, data / "state/source_health.json", before_save=save_events
    )
    if remote:
        with ingest_store.connect() as db:
            changes = grouped.new + grouped.revised + grouped.touched
            ingest_store.save_batch(
                db, results, changes, ingest_store.health(data), now, expected
            )
        ingest_store.fetch_descriptions(now)
    return results, grouped


KST = ZoneInfo("Asia/Seoul")
# Recent-card matching and shown history assume near-current publishing.
MAX_BACKFILL_DAYS = 7
MODEL_SETTINGS = {
    "model": "RADAR_MODEL",
    "daily_budget_usd": "RADAR_DAILY_BUDGET_USD",
    "input_usd_per_million": "RADAR_INPUT_USD_PER_MILLION",
    "output_usd_per_million": "RADAR_OUTPUT_USD_PER_MILLION",
}


def _load_research(batch_date):
    from . import ingest_store
    from .research import load_batch

    with ingest_store.connect(url_env="RESEARCH_DATABASE_URL") as db:
        db.execute("SET TRANSACTION READ ONLY")
        return load_batch(db, batch_date)


def _validation_issue(scope, error):
    code, _, context = str(error).partition(" ")
    editorial_codes = {
        "source_mismatch",
        "hash_mismatch",
        "schema_invalid",
        "invalid_path",
        "unreadable_file",
        "unknown_card_id",
        "unknown_claim_id",
        "invalid_detail_ref",
        "unlisted_detail",
        "unlisted_file",
        "unknown_technology_id",
        "invalid_relation_ref",
    }
    if scope == "editorial" and code in editorial_codes and context.startswith("file="):
        file = context.split()[0].removeprefix("file=")
        reason = code
    else:
        code = "invalid_snapshot"
        file = EDITORIAL_MANIFEST if scope == "editorial" else "manifest.json"
        reason = type(error).__name__
    field = "source_sha256" if code == "source_mismatch" else "files"
    print(
        f"{scope}.{code} file={file} field={field} reason={reason} next=regenerate_snapshot",
        file=sys.stderr,
    )
    return f"{scope}.{code}"


def _validate_data(data, strict):
    research_ok = True
    try:
        with transaction(data, write=False):
            validate_snapshot(data, references=True)
    except (OSError, ValueError) as error:
        research_ok = False
        _validation_issue("research", error)
    print("research: ok" if research_ok else "research: invalid")

    status = "not_published"
    try:
        with transaction(data, write=False, editorial=True):
            if (data / EDITORIAL_MANIFEST).exists():
                research = Manifest.model_validate_json(
                    (data / "manifest.json").read_bytes()
                ).published
                check_editorial(data, research)
                status = "ok"
    except (OSError, ValueError) as error:
        _validation_issue("editorial", error)
        status = "invalid"
    print(f"editorial: {status}")
    return int(not research_ok or (strict and status == "invalid"))


def _run_command(arguments, data):
    started = datetime.now(timezone.utc)
    day = arguments.date or started.astimezone(KST).date()
    now = (
        started
        if day == started.astimezone(KST).date()
        else datetime.combine(day, time(7), KST)
    )
    stats = {}
    evaluator = None
    budget_before = None

    with transaction(data) as stage:
        path = stage / "manifest.json"
        old = validate_snapshot(stage) if path.exists() else None
        published = old.published if old else None

        def run_status(outcome, *, failed_stage=None, message=None):
            return Manifest(
                published=published,
                last_success_at=old.last_success_at if old else None,
                last_run=LastRun(
                    run_id=uuid4().hex,
                    date=day,
                    started_at=started,
                    finished_at=datetime.now(timezone.utc),
                    outcome=outcome,
                    failed_stage=failed_stage,
                    message=message,
                    sources=SourceCounts(active=0, complete=0, partial=0, failed=0),
                ),
            )

        if published and (
            day < published.date or (day == published.date and not arguments.force)
        ):
            manifest = run_status("skipped")
        else:
            try:
                stats["stage"] = "research"
                if arguments.no_llm:
                    load, model, fetch = demo_research(now)
                    settings = load_research_settings(arguments.merge_config)
                else:
                    required = (
                        *MODEL_SETTINGS.values(),
                        "OPENAI_API_KEY",
                        "RESEARCH_DATABASE_URL",
                    )
                    missing = [name for name in required if not os.environ.get(name)]
                    if missing:
                        raise ValueError("Missing settings: " + ", ".join(missing))
                    values = {
                        key: os.environ[name] for key, name in MODEL_SETTINGS.items()
                    }
                    if limit := os.environ.get("RADAR_MAX_CALLS"):
                        values["max_calls"] = limit
                    config = ModelConfig(**values)
                    settings = load_research_settings(arguments.merge_config)
                    evaluator = OpenAIEvaluator(
                        config, os.environ["OPENAI_API_KEY"], data, started
                    )
                    budget_before = evaluator.budget_state()
                    load, model, fetch = _load_research, evaluator, enrich
                manifest = run_research(
                    stage,
                    now,
                    load=load,
                    evaluator=model,
                    fetch=fetch,
                    settings=settings,
                    force=arguments.force,
                    stats=stats,
                )
                if manifest.last_run.outcome == "ok":
                    stats["stage"] = "prune"
                    injection("prune")
                    cutoff = (day - timedelta(days=RETENTION_DAYS)).isoformat()
                    active_references = {
                        card.event_id
                        for name in manifest.published.files
                        if name.startswith("briefings/") and Path(name).stem >= cutoff
                        for card in load_briefing((stage / name).read_bytes()).cards
                    }
                    prune(stage, day, protected_events=active_references)
                    stats["stage"] = "publish"
                    validate_snapshot(stage, references=True)
            except Exception as exc:
                reset_stage(data, stage)
                stage_name = stats.get("stage", "research")
                message = (
                    str(exc)
                    if str(exc).startswith("Missing settings: ")
                    else type(exc).__name__
                )
                manifest = run_status(
                    "failed", failed_stage=stage_name, message=message
                )
                print(f"{stage_name}: {message}")

        # Keep wall-clock execution timestamps for explicit historical dates.
        manifest.last_run.started_at = started
        manifest.last_run.finished_at = datetime.now(timezone.utc)
        if manifest.last_run.outcome != "skipped":
            write_json_atomic(path, manifest.model_dump(mode="json"))
        usage = {
            "input_tokens": 0,
            "output_tokens": 0,
            "calls": 0,
            "estimated_usd": "0",
        }
        if budget_before is not None:
            after = evaluator.budget_state()
            usage = {
                key: getattr(after, key) - getattr(budget_before, key)
                for key in ("calls", "input_tokens", "output_tokens")
            }
            usage["estimated_usd"] = str(
                after.estimated_usd - budget_before.estimated_usd
            )
        stats.pop("stage", None)
        summary = {
            **manifest.last_run.model_dump(mode="json"),
            **usage,
            "counts": stats,
        }
        if manifest.last_run.outcome != "skipped":
            upsert_jsonl(stage / "runs" / f"{day:%Y-%m}.jsonl", [summary], "run_id")

    if manifest.published and manifest.last_run.outcome in {"ok", "skipped"}:
        try:
            editorial = publish_editorial(
                data,
                day,
                manifest.published.run_id,
                preview=arguments.no_llm,
                config=arguments.merge_config,
            )
            summary["editorial"] = {"outcome": editorial}
        except Exception as error:
            code = _validation_issue("editorial", error)
            summary["editorial"] = {"outcome": "failed", "code": code}

    if evaluator is not None and os.environ.get("DATABASE_URL"):
        import logging
        from . import ingest_store

        try:
            with ingest_store.connect() as db:
                ingest_store.record_run_usage(
                    db,
                    manifest.last_run.run_id,
                    evaluator.usage_by_stage,
                    evaluator.verdicts,
                )
        except Exception as exc:
            logging.warning(
                "Run observation connection failed (%s)", type(exc).__name__
            )

    write_json_atomic(Path("out/run-log.json"), {"run": summary})
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m radar")
    commands = parser.add_subparsers(dest="command", required=True)
    from . import evaluate_gold, gold

    evaluate_gold.register(commands)
    gold.register(commands)
    ingest = commands.add_parser("ingest-db", help="Manage PostgreSQL collection state")
    ingest.add_argument(
        "mode", choices=["dry-run", "migrate", "import", "compare", "export", "stats"]
    )
    ingest.add_argument("--data", type=Path, default=Path("data"))
    export = commands.add_parser(
        "export-schema", help="Export the Radar JSON Schema contracts"
    )
    export.add_argument("--output", type=Path, default=Path("schemas"))
    sources = commands.add_parser("sources")
    source_commands = sources.add_subparsers(dest="source_command", required=True)
    verify = source_commands.add_parser(
        "verify", help="Check source responses and dates"
    )
    verify.add_argument("--config", type=Path, default=Path("config/sources.yaml"))
    collect_cmd = commands.add_parser(
        "collect", help="Measure the collection window or record events without a model"
    )
    mode = collect_cmd.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--record", action="store_true")
    collect_cmd.add_argument("--config", type=Path, default=Path("config/sources.yaml"))
    collect_cmd.add_argument("--data", type=Path, default=Path("data"))
    collect_cmd.add_argument("--merge-config", type=Path, default=Path("config"))
    validate = commands.add_parser(
        "validate-data", help="Verify the briefing manifest and data"
    )
    validate.add_argument("--data", type=Path, default=Path("data"))
    validate.add_argument(
        "--strict", action="store_true", help="Fail on invalid Editorial data"
    )
    run = commands.add_parser("run", help="Build and publish a briefing snapshot")
    run.add_argument("--data", type=Path)
    run.add_argument("--date", type=date.fromisoformat, help="Briefing date in Korea")
    run.add_argument("--force", action="store_true", help="Regenerate the latest date")
    run.add_argument("--merge-config", type=Path, default=Path("config"))
    run.add_argument(
        "--no-llm", action="store_true", help="Publish synthetic preview data locally"
    )
    run.add_argument(
        "--editorial-shadow",
        action="store_true",
        help="Run Editorial in shadow without publishing",
    )
    run.add_argument(
        "--publish-agent-feed",
        action="store_true",
        help="Publish the verified live Agent feed for the current Research snapshot",
    )
    run.add_argument(
        "--recorded-editorial",
        type=Path,
        help="Recorded Curator and Editor JSON for shadow replay",
    )
    rebuild = commands.add_parser(
        "rewind", help="Drop publications from a date on so they can be rebuilt"
    )
    rebuild.add_argument("--since", type=date.fromisoformat, required=True)
    rebuild.add_argument("--data", type=Path, default=Path("data"))
    arguments = parser.parse_args()
    if arguments.command == "rewind":
        from .rewind import rewind

        rewind(arguments.data, arguments.since)
        print(f"Rewound to before {arguments.since}")
        return

    if arguments.command == "eval":
        evaluate_gold.command(arguments)
        return
    if arguments.command == "gold":
        gold.command(arguments)
        return
    if arguments.command == "ingest-db":
        from .ingest_store import command

        command(arguments.mode, arguments.data)
        return
    if arguments.command == "run":
        data = arguments.data or Path("data")

        def editorial_evaluator():
            from .editorial.sdk import require_sdk

            try:
                require_sdk()
            except RuntimeError as exc:
                parser.exit(1, f"{exc} Run: uv sync --extra editorial\n")
            missing = [
                name
                for name in (*MODEL_SETTINGS.values(), "OPENAI_API_KEY")
                if not os.environ.get(name)
            ]
            if missing:
                parser.error("Missing settings: " + ", ".join(missing))
            settings = {key: os.environ[name] for key, name in MODEL_SETTINGS.items()}
            if limit := os.environ.get("RADAR_MAX_CALLS"):
                settings["max_calls"] = limit
            return OpenAIEvaluator(
                ModelConfig(**settings),
                os.environ["OPENAI_API_KEY"],
                data,
                datetime.now(KST),
            )

        if arguments.publish_agent_feed:
            from .editorial.curate import publish_agent_feed

            if (
                arguments.editorial_shadow
                or arguments.recorded_editorial is not None
                or arguments.force
                or arguments.no_llm
            ):
                parser.error(
                    "--publish-agent-feed cannot be combined with shadow, recorded, force, or no-llm"
                )
            try:
                outcome = publish_agent_feed(
                    data,
                    Path("out/editorial-shadow"),
                    arguments.date,
                    editorial_evaluator,
                )
            except (OSError, StageFailure, SnapshotConflict, ValueError) as exc:
                parser.exit(
                    1, f"Editorial agent publication failed ({type(exc).__name__})\n"
                )
            print(f"Editorial agent publication: {outcome}")
            return
        if arguments.editorial_shadow:
            from .editorial.curate import run_live_shadow, run_recorded_shadow

            if arguments.force or arguments.no_llm:
                parser.error(
                    "--editorial-shadow cannot be combined with --force or --no-llm"
                )
            destination = Path("out/editorial-shadow")
            try:
                if arguments.recorded_editorial is not None:
                    path, reused = run_recorded_shadow(
                        data, arguments.recorded_editorial, destination, arguments.date
                    )
                else:
                    evaluator = editorial_evaluator()
                    path, reused = run_live_shadow(
                        data, evaluator, destination, arguments.date
                    )
            except (OSError, StageFailure, ValueError) as exc:
                parser.exit(1, f"Editorial shadow failed ({type(exc).__name__})\n")
            print(f"Editorial shadow {'reused' if reused else 'written'}: {path}")
            return
        if arguments.recorded_editorial is not None:
            parser.error("--recorded-editorial requires --editorial-shadow")
        if arguments.no_llm and (
            arguments.data is None
            or data.resolve().is_relative_to(Path("data").resolve())
        ):
            parser.error("--no-llm requires a separate --data preview directory")
        today = datetime.now(KST).date()
        if arguments.date and arguments.date > today:
            parser.error("--date cannot be in the future in Korea")
        if (
            arguments.date
            and not arguments.no_llm
            and arguments.date < today - timedelta(days=MAX_BACKFILL_DAYS)
        ):
            parser.error(
                f"--date can go back at most {MAX_BACKFILL_DAYS} days; "
                "only recent research batches are published"
            )
        try:
            manifest = _run_command(arguments, data)
        except (SnapshotConflict, OSError, ValueError) as exc:
            parser.exit(1, f"Snapshot publication failed ({type(exc).__name__})\n")
        outcome = manifest.last_run.outcome
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"outcome={outcome}", file=stream)
                runs = manifest.last_run.sources
                if runs.active:
                    seen = runs.active - runs.failed
                    print(f"coverage={seen}/{runs.active}", file=stream)
        print(f"{manifest.last_run.date}: {outcome}")
        raise SystemExit(1 if outcome == "failed" else 0)

    if arguments.command == "validate-data":
        status = _validate_data(arguments.data, arguments.strict)
        if status:
            raise SystemExit(status)
        return

    if arguments.command in {"sources", "collect"}:
        now = datetime.now(timezone.utc)
        sources = load_sources(arguments.config)
        if arguments.command == "collect" and arguments.record:
            with transaction(arguments.data, write=False):
                results, grouped = _collect_events(
                    sources, now, arguments.data, arguments.merge_config
                )
            print(
                f"events: {len(grouped.observed)} observed, {len(grouped.new)} new, {len(grouped.revised)} revised, {len(grouped.touched)} touched"
            )
        elif arguments.command == "collect":
            results = collect_with_health(
                sources, now, arguments.data / "state/source_health.json", dry_run=True
            )
        else:
            results = collect(sources, now)
        print(
            "source\tcompleteness\titems\tdated\tnewest_age_hours\trequests\telapsed_ms\tpartial_reasons\terror"
        )
        for result in results:
            dates = [item.published_at for item in result.items if item.published_at]
            age = f"{(now - max(dates)).total_seconds() / 3600:.1f}" if dates else "-"
            print(
                result.source.id,
                result.completeness,
                len(result.items),
                len(dates),
                age,
                result.requests,
                result.elapsed_ms,
                ",".join(result.partial_reasons) or "-",
                result.error or "-",
                sep="\t",
            )
        if not results or all(result.completeness == "failed" for result in results):
            raise SystemExit(1)
        return

    for name, model in SCHEMAS.items():
        write_json_atomic(
            arguments.output / f"{name}.schema.json", model.model_json_schema()
        )


if __name__ == "__main__":
    main()
