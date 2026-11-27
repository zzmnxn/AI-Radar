"""Offline replay of baseline screening and rubric ranking against labeled cases."""

import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


def metrics(rows, predictions):
    pairs = [
        (r["label"], predictions.get(r["case_id"]))
        for r in rows
        if r["label"] in {"must", "useful", "skip"}
    ]
    positive = {"must", "useful"}
    tp = sum(actual in positive and pred in positive for actual, pred in pairs)
    predicted = sum(pred in positive for _, pred in pairs)
    relevant = sum(a in positive for a, _ in pairs)

    def ratio(a, b):
        return a / b if b else None

    return dict(
        cases=len(pairs),
        precision=ratio(tp, predicted),
        recall=ratio(tp, relevant),
        f1=ratio(2 * tp, predicted + relevant),
        must_recall=ratio(
            sum(a == p == "must" for a, p in pairs), sum(a == "must" for a, _ in pairs)
        ),
        interruption_rate=ratio(
            sum(a == "skip" and p in positive for a, p in pairs),
            sum(a == "skip" for a, _ in pairs),
        ),
        coverage=ratio(sum(p is not None for _, p in pairs), len(pairs)),
        accuracy=ratio(sum(a == p for a, p in pairs), len(pairs)),
    )


def evaluate(db, evaluator, rows, split, variant, label, *, development=()):
    from psycopg.types.json import Jsonb
    from .experiment import replay

    rows = [r for r in rows if r["label"] in {"must", "useful", "skip"}]

    def summarize(predictions):
        report = {"overall": metrics(rows, predictions)}
        for field in ("origin", "source_kind"):
            groups = {}
            for row in rows:
                groups.setdefault(row[field] or "unspecified", []).append(row)
            report["by_" + field] = {
                group: metrics(items, predictions) for group, items in groups.items()
            }
        return report

    batch = [
        (
            r["case_id"],
            (
                "[engineering blog] "
                if (r.get("stratum") or {}).get("engineering")
                else ""
            )
            + r["title"]
            + " "
            + (r["description"] or ""),
        )
        for r in rows
    ]
    if variant == "rubric":
        batch = [
            (key, text, row["source_kind"])
            for (key, text), row in zip(batch, rows, strict=True)
        ]
    result = replay(
        db,
        evaluator,
        batch,
        split=split,
        variant=variant,
        label=label,
        summarize=summarize,
        development=development,
    )
    usage = {key: result[key] for key in ("calls", "input_tokens", "output_tokens")}
    usage["cost_usd"] = str(result["cost_usd"])
    usage["tokens_per_case"] = (
        (result["input_tokens"] + result["output_tokens"]) / len(rows) if rows else None
    )
    result["metrics"]["usage"] = usage
    db.execute(
        "UPDATE experiment_run SET metrics=%s WHERE run_id=%s",
        (Jsonb(result["metrics"]), result["run_id"]),
    )
    return result


def register(commands):
    cmd = commands.add_parser("eval")
    cmd.add_argument("--split", choices=["dev", "holdout"], default="dev")
    cmd.add_argument("--variant", choices=["baseline", "rubric"], default="baseline")
    cmd.add_argument("--prompt", type=Path)
    cmd.add_argument("--model")
    cmd.add_argument("--label", default="")


def command(args):
    from .gold import load
    from .ingest_store import connect
    from .llm import ModelConfig, OpenAIEvaluator

    config = ModelConfig(
        model=args.model or os.environ["RADAR_MODEL"],
        daily_budget_usd="0.30",
        input_usd_per_million=os.environ["RADAR_INPUT_USD_PER_MILLION"],
        output_usd_per_million=os.environ["RADAR_OUTPUT_USD_PER_MILLION"],
    )
    with connect() as db, TemporaryDirectory() as directory:
        db.autocommit = True
        path = Path(directory)
        evaluator = OpenAIEvaluator(
            config,
            os.environ["OPENAI_API_KEY"],
            path,
            datetime.now(timezone.utc),
            budget_path=path / "eval-budget.json",
        )
        if args.prompt:
            prompt = args.prompt.read_text(encoding="utf-8")
            if args.variant == "rubric":
                evaluator.rank_prompt = prompt
            else:
                evaluator.screen_prompt = prompt
        rows = load(db, args.split)
        development = ()
        if args.variant == "rubric":
            development = rows if args.split == "dev" else load(db, "dev")
        result = evaluate(
            db,
            evaluator,
            rows,
            args.split,
            args.variant,
            args.label,
            development=development,
        )
    report = result["metrics"]
    print(result["run_id"], result["status"])
    print("group", *report["overall"], sep="\t")
    for name, row in [
        ("overall", report["overall"]),
        *(
            (f"{dimension}/{k}", v)
            for dimension in ("by_origin", "by_source_kind")
            for k, v in report[dimension].items()
        ),
    ]:
        print(name, *("—" if v is None else f"{v:.4g}" for v in row.values()), sep="\t")
    print(" ".join(f"{k}={v}" for k, v in report["usage"].items()))
