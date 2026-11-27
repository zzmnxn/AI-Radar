"""Shared rubric scoring and source thresholds for replay and candidate selection."""

from collections import Counter
from hashlib import sha256
from pathlib import Path

from pydantic import Field

from .models import Contract

RANK_BATCH = 30
RANK_TEXT_CHARS = 220
RANK_OUTPUT_TOKENS = 900
EXAMPLES_PER_LABEL = 2
THRESHOLDS = {"official": 55, "research": 60, "product": 60, "community": 70}
DEFAULT_THRESHOLD = 75
MUST_SCORE = 85
RECHECK_MARGIN = 3
RANK_PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "rank.md"


class Score(Contract):
    number: int = Field(strict=True, ge=1)
    score: int = Field(strict=True, ge=0, le=100)


class Scores(Contract):
    scores: list[Score]


def threshold(source):
    return THRESHOLDS.get(source, DEFAULT_THRESHOLD)


def verdict(score, source):
    if score >= MUST_SCORE:
        return "must"
    return "useful" if score >= threshold(source) else "skip"


def policy():
    return {
        "thresholds": THRESHOLDS,
        "default_threshold": DEFAULT_THRESHOLD,
        "must_score": MUST_SCORE,
        "recheck_margin": RECHECK_MARGIN,
    }


def example_rows(development, candidates):
    ids = {row[0] for row in candidates}
    texts = [" ".join(row[1].casefold().split()) for row in candidates]
    examples = []
    counts = Counter()
    for row in sorted(development, key=lambda row: row["case_id"]):
        label = row["label"]
        if (
            row["split"] != "dev"
            or row["case_id"] in ids
            or label not in ("must", "useful", "skip")
            or counts[label] >= EXAMPLES_PER_LABEL
        ):
            continue
        title = " ".join(row["title"].split())
        if not title or any(
            text == title.casefold() or text.startswith(title.casefold() + " ")
            for text in texts
        ):
            continue
        examples.append((title[:RANK_TEXT_CHARS], label))
        counts[label] += 1
    return examples


def rank_batch(evaluator, rows, examples):
    scores = evaluator.rank(rows, examples)
    if scores is None:
        return None
    borderline = [
        row
        for row in rows
        if min(
            abs(scores[row[0]] - threshold(row[2])),
            abs(scores[row[0]] - MUST_SCORE),
        )
        <= RECHECK_MARGIN
    ]
    if borderline:
        second = evaluator.rank(borderline, examples)
        if second is not None:
            for key, score in second.items():
                scores[key] = (scores[key] + score) / 2
    return scores


def rank_candidates(evaluator, candidates, development):
    scores = {}
    for start in range(0, len(candidates), RANK_BATCH):
        batch = candidates[start : start + RANK_BATCH]
        ranked = rank_batch(evaluator, batch, example_rows(development, batch))
        if ranked is None:
            if not evaluator.last_budget_block:
                return None
            break
        scores.update(ranked)
        if evaluator.last_budget_block:
            break
    if not scores:
        return None
    prompt_hash = sha256(evaluator.rank_prompt.encode()).hexdigest()
    for key, _, source in candidates:
        if key in scores:
            label = verdict(scores[key], source)
            evaluator.verdicts[key] = (
                {"must": "must_read", "useful": "keep", "skip": "drop"}[label],
                f"루브릭 {scores[key]:g}점",
                prompt_hash,
            )
    return scores
