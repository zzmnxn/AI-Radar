"""Replay ranking batches with a separate ledger and a durable cost reservation."""

import hashlib
import json
from decimal import Decimal
from uuid import uuid4

from psycopg.types.json import Jsonb

from .llm import SCREEN_BATCH
from .ranking import RANK_BATCH, example_rows, policy, rank_batch, verdict

RUN_CAP = Decimal("0.30")
MONTH_CAP = Decimal("5")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def replay(db, evaluator, rows, *, split, variant, label, summarize, development=()):
    run_id = uuid4().hex
    rubric = variant == "rubric"
    prompt = evaluator.rank_prompt if rubric else evaluator.screen_prompt
    prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
    batch_size = RANK_BATCH if rubric else SCREEN_BATCH
    model = evaluator.config.model
    spec = {"name": variant, "model": model, "prompt_hash": prompt_hash}
    if rubric:
        spec["policy"] = policy()
    predictions = {}
    scores = {}

    def record(batch, output):
        if rubric:
            scores.update(output)
            predictions.update(
                {key: verdict(output[key], source) for key, _, source in batch}
            )
        else:
            predictions.update(output)

    status = "complete"
    # Autocommit connections persist the reservation before making a paid request.
    # A terminated process leaves a conservative charge for the unfinished run.
    db.execute("SELECT pg_advisory_lock(91200051)")
    try:
        spent = db.execute("""SELECT coalesce(sum(cost_usd),0) FROM experiment_run
            WHERE started_at >= date_trunc('month',now() AT TIME ZONE 'Asia/Seoul') AT TIME ZONE 'Asia/Seoul'""").fetchone()[
            0
        ]
        limit = max(Decimal(0), min(RUN_CAP, MONTH_CAP - spent))
        evaluator.config = evaluator.config.model_copy(
            update={"daily_budget_usd": limit}
        )
        db.execute(
            """INSERT INTO experiment_run (run_id,label,variant,split,status)
            VALUES (%s,%s,%s,%s,'running')""",
            (run_id, label, Jsonb(spec), split),
        )
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            examples = example_rows(development, batch) if rubric else []
            case_hash = digest([spec, examples, batch]) if rubric else digest(batch)
            key = digest([prompt_hash, model, case_hash])
            cached = db.execute(
                "SELECT output FROM judgment_cache WHERE cache_key=%s", (key,)
            ).fetchone()
            if cached:
                record(batch, cached[0])
                continue
            before = evaluator.budget_state()
            db.execute(
                "UPDATE experiment_run SET cost_usd=%s WHERE run_id=%s", (limit, run_id)
            )
            if rubric:
                output = rank_batch(evaluator, batch, examples)
            else:
                screened = evaluator.screen(batch)
                output = None
                if screened is not None:
                    drop, must = screened
                    output = {
                        key: "skip"
                        if key in drop
                        else "must"
                        if key in must
                        else "useful"
                        for key, _ in batch
                    }
            after = evaluator.budget_state()
            with db.transaction():
                db.execute(
                    """UPDATE experiment_run SET cost_usd=%s,calls=%s,input_tokens=%s,output_tokens=%s WHERE run_id=%s""",
                    (
                        after.estimated_usd,
                        after.calls,
                        after.input_tokens,
                        after.output_tokens,
                        run_id,
                    ),
                )
                if output is not None and evaluator.last_failure is None:
                    db.execute(
                        """INSERT INTO judgment_cache (cache_key,prompt_hash,model,case_hash,output,input_tokens,output_tokens)
                        VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            key,
                            prompt_hash,
                            model,
                            case_hash,
                            Jsonb(output),
                            after.input_tokens - before.input_tokens,
                            after.output_tokens - before.output_tokens,
                        ),
                    )
            if output is not None:
                record(batch, output)
            if evaluator.last_budget_block:
                status = "capped"
                break
        metrics = summarize(predictions)
        if rubric:
            metrics["scores"] = scores
        state = evaluator.budget_state()
        db.execute(
            "UPDATE experiment_run SET status=%s,finished_at=now(),metrics=%s WHERE run_id=%s",
            (status, Jsonb(metrics), run_id),
        )
        return dict(
            run_id=run_id,
            status=status,
            metrics=metrics,
            calls=state.calls,
            input_tokens=state.input_tokens,
            output_tokens=state.output_tokens,
            cost_usd=state.estimated_usd,
        )
    finally:
        db.execute("SELECT pg_advisory_unlock(91200051)")
