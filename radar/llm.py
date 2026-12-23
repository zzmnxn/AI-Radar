import http.client
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import Field, ValidationError

from .models import Contract, Count, Usage
from .research_cards import SynthCard
from .research_events import Clusters
from .storage import write_json_atomic

CLUSTER_OUTPUT_TOKENS = 4_000
# A night has 100+ findings, above the default per-call input ceiling.
# The daily budget still bounds the cost.
RESEARCH_INPUT_TOKENS = 60_000
SYNTH_OUTPUT_TOKENS = 5_000
JUDGE_OUTPUT_TOKENS = 256
HEADLINE_OUTPUT_TOKENS = 256
HEADLINE_INPUT_TOKENS = 4500
JUDGE_INPUT_TOKENS = 3000
BYTES_PER_TOKEN = 3
MAX_RESPONSE_BYTES = 256_000
TOKEN_UNIT = Decimal(1_000_000)


Failure = Literal[
    "budget",
    "api_error",
    "fetch_transient",
    "fetch_permanent",
    "schema_error",
    "input_too_large",
    "price_unknown",
]
Support = Literal["supported", "partial", "unsupported", "nei"]


class TokenPrice(Contract):
    input: Decimal = Field(ge=0, allow_inf_nan=False)
    output: Decimal = Field(ge=0, allow_inf_nan=False)


class EditorialCaps(Contract):
    daily: Count = 7
    weekly: Count = 3
    monthly: Count = 2


class ModelConfig(Contract):
    model: str = Field(min_length=1)
    daily_budget_usd: Decimal = Field(ge=0, allow_inf_nan=False)
    input_usd_per_million: Decimal = Field(gt=0, allow_inf_nan=False)
    output_usd_per_million: Decimal = Field(gt=0, allow_inf_nan=False)
    max_calls: int = Field(default=101, ge=1, le=500)
    max_input_tokens: int = Field(default=20_000, ge=1)

    models: dict[str, str | None] = Field(default_factory=dict)
    prices: dict[str, TokenPrice] = Field(default_factory=dict)
    editorial_caps: EditorialCaps = Field(default_factory=EditorialCaps)

    def model_for(self, role: str) -> str:
        return self.models.get(role) or self.model

    @classmethod
    def from_pipeline(cls, directory: Path, **values):
        config = yaml.safe_load(
            (directory / "pipeline.yaml").read_text(encoding="utf-8")
        )
        values.update(
            {
                key: config[key]
                for key in ("models", "prices", "editorial_caps")
                if key in config
            }
        )
        return cls(**values)


class Judgment(Contract):
    verdicts: list[Support]


class Concept(Contract):
    name: str = Field(min_length=1, max_length=60, description="개념 이름, 영어 원어")
    items: list[int] = Field(min_length=1, max_length=50)


class Concepts(Contract):
    concepts: list[Concept] = Field(max_length=15)


CONCEPT_TITLES = 300
# A busy day (the first run saw ~1,300 new titles) is split into batches.
CONCEPT_BATCHES = 5
CONCEPT_TITLE_CHARS = 120
CONCEPT_OUTPUT_TOKENS = 1_500


class Headline(Contract):
    headline_ko: str = Field(min_length=1, max_length=30)


class BudgetState(Contract):
    date: str
    calls: Count = 0
    # Lane counters survive restarts and reset on their respective KST boundaries.
    editorial_calls: Count = 0
    weekly_calls: Count = 0
    monthly_calls: Count = 0
    estimated_usd: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    input_tokens: Count = 0
    output_tokens: Count = 0


class ModelError(Exception):
    def __init__(self, message, kind: Failure = "api_error"):
        self.kind = kind
        super().__init__(message)


def _status_failure(status) -> Failure:
    # Auth, rate-limit and server errors are not the item's fault, so retry instead of
    # counting them against the item as an invalid answer.
    if status in {401, 403, 408, 429} or status >= 500:
        return "api_error"
    return "schema_error"


def _validation_detail(exc: ValidationError):
    # Field paths and error types only: never echo model output or source text.
    return "; ".join(
        f"{'.'.join(map(str, error['loc'])) or '$'}:{error['type']}"
        for error in exc.errors()[:8]
    )


def _post(payload, key):
    connection = http.client.HTTPSConnection("api.openai.com", timeout=60)
    try:
        connection.request(
            "POST",
            "/v1/responses",
            body=json.dumps(payload, ensure_ascii=False).encode(),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ModelError(
                    f"HTTP {response.status}", _status_failure(response.status)
                )
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ModelError("response too large", "schema_error")
            return json.loads(body)
    except ValueError as exc:
        raise ModelError("invalid response JSON", "schema_error") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ModelError(type(exc).__name__) from exc
    finally:
        connection.close()


def _structured_schema(node):
    if isinstance(node, list):
        return [_structured_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    # Keep the numeric and array limits Structured Outputs enforces; string lengths are
    # unsupported, so they live in descriptions and are validated locally.
    constraints = {
        "default",
        "discriminator",
        "format",
        "minLength",
        "maxLength",
        "pattern",
        "title",
        "uniqueItems",
    }
    schema = {
        "anyOf" if key == "oneOf" else key: (
            {name: _structured_schema(value) for name, value in value.items()}
            if key in {"properties", "$defs"}
            else _structured_schema(value)
        )
        for key, value in node.items()
        if key not in constraints
    }
    if "properties" in schema:
        schema["required"] = list(schema["properties"])
    return schema


class OpenAIEvaluator:
    def __init__(self, config, key, data: Path, now, *, post=_post, budget_path=None):
        self.config = config
        self.key = key
        self.eval_budget = budget_path is not None
        self.path = budget_path or data / "state" / "llm-budget.json"
        self.day = now.astimezone(ZoneInfo("Asia/Seoul")).date().isoformat()
        self.post = post
        prompt_dir = Path(__file__).resolve().parent.parent / "prompts"
        self.judge_prompt = (prompt_dir / "judge.md").read_text(encoding="utf-8")
        self.headline_prompt = (prompt_dir / "headline.md").read_text(encoding="utf-8")
        self.concept_prompt = (prompt_dir / "concepts.md").read_text(encoding="utf-8")
        self.cluster_prompt = (prompt_dir / "cluster.md").read_text(encoding="utf-8")
        self.synth_prompt = (prompt_dir / "synthesize.md").read_text(encoding="utf-8")
        self.judge_schema = _structured_schema(Judgment.model_json_schema())
        self.usage_by_stage = {}
        self.last_error = None
        self.last_budget_block = False
        self.last_failure = None
        self.last_usage = Usage(input_tokens=0, output_tokens=0)

    def budget_state(self):
        if self.path.exists():
            state = BudgetState.model_validate_json(self.path.read_bytes())
            if state.date == self.day:
                return state
            if state.date > self.day:
                raise ValueError("Budget date is newer than the current KST date")
            previous = date.fromisoformat(state.date)
            current = date.fromisoformat(self.day)
            return BudgetState(
                date=self.day,
                weekly_calls=state.weekly_calls
                if previous.isocalendar()[:2] == current.isocalendar()[:2]
                else 0,
                monthly_calls=state.monthly_calls
                if state.date[:7] == self.day[:7]
                else 0,
            )
        return BudgetState(date=self.day)

    def _cost(self, input_tokens, output_tokens, *, model):
        if price := self.config.prices.get(model):
            return (
                input_tokens * price.input + output_tokens * price.output
            ) / TOKEN_UNIT
        if model != self.config.model:
            self.last_failure = "price_unknown"
            self.last_error = "price_unknown"
            raise ModelError("price_unknown", "price_unknown")
        return (
            input_tokens * self.config.input_usd_per_million
            + output_tokens * self.config.output_usd_per_million
        ) / TOKEN_UNIT

    def reserve_editorial(
        self, input_tokens, output_tokens, *, lane="daily", model=None
    ):
        """Reserve one bounded Editorial SDK call in the shared daily ledger.

        The reservation is deliberately retained when a provider fails before it
        reports usage.  This matches Research's conservative accounting and keeps
        the lane cap effective across retries.
        """
        if any(
            type(value) is not int or value < 0
            for value in (input_tokens, output_tokens)
        ):
            raise ValueError("editorial budget values must be non-negative integers")
        self.last_budget_block = False
        self.last_failure = None
        budget = self.budget_state()
        counter = {
            "daily": "editorial_calls",
            "weekly": "weekly_calls",
            "monthly": "monthly_calls",
        }[lane]
        lane_calls = getattr(budget, counter)
        max_calls = getattr(self.config.editorial_caps, lane)
        reservation = self._cost(
            input_tokens, output_tokens, model=model or self.config.model
        )
        if (
            budget.calls + 1 > self.config.max_calls
            or lane_calls + 1 > max_calls
            or budget.estimated_usd + reservation > self.config.daily_budget_usd
        ):
            self.last_budget_block = True
            self.last_failure = "budget"
            return None
        budget.calls += 1
        setattr(budget, counter, lane_calls + 1)
        budget.estimated_usd += reservation
        write_json_atomic(self.path, budget.model_dump(mode="json"))
        return reservation

    def finish_editorial(
        self,
        reservation,
        role,
        *,
        model,
        lane="daily",
        input_tokens=None,
        output_tokens=None,
    ):
        """Record reported SDK usage, retaining the reservation when it is absent."""
        if (input_tokens is not None or output_tokens is not None) and any(
            type(value) is not int or value < 0
            for value in (input_tokens, output_tokens)
        ):
            raise ValueError("editorial usage must be non-negative integers")
        budget = self.budget_state()
        cost = reservation
        used_input = used_output = 0
        if input_tokens is not None and output_tokens is not None:
            used_input, used_output = input_tokens, output_tokens
            cost = self._cost(used_input, used_output, model=model)
            budget.input_tokens += used_input
            budget.output_tokens += used_output
            budget.estimated_usd += cost - reservation
            self.last_usage = Usage(input_tokens=used_input, output_tokens=used_output)
        stage = f"editorial_{role}" if lane == "daily" else f"editorial_{lane}_{role}"
        totals = self.usage_by_stage.setdefault(
            stage,
            {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": Decimal(0)},
        )
        totals["calls"] += 1
        totals["input_tokens"] += used_input
        totals["output_tokens"] += used_output
        totals["cost_usd"] += cost
        write_json_atomic(self.path, budget.model_dump(mode="json"))

    @staticmethod
    def _untrusted(source):
        body = (
            json.dumps(source, ensure_ascii=False)
            .replace("<", r"\u003c")
            .replace(">", r"\u003e")
        )
        return f"<untrusted_source>\n{body}\n</untrusted_source>"

    def judge(self, evidence):
        result = self._request(
            self.judge_prompt,
            self.judge_schema,
            Judgment,
            "radar_judgment",
            self._untrusted(evidence),
            JUDGE_OUTPUT_TOKENS,
            stage="judge",
        )
        if result is None:
            return None
        if len(result.verdicts) != len(evidence):
            # The caller asks again in smaller batches.
            self.last_failure = "schema_error"
        return result.verdicts

    def cluster(self, findings, recent):
        """Group research findings; None on failure so the caller keeps URL rules."""
        result = self._request(
            self.cluster_prompt,
            _structured_schema(Clusters.model_json_schema()),
            Clusters,
            "radar_cluster",
            self._untrusted({"findings": findings, "recent": recent}),
            CLUSTER_OUTPUT_TOKENS,
            stage="cluster",
            input_limit=RESEARCH_INPUT_TOKENS,
        )
        return result.groups if result else None

    def synthesize(self, payload):
        """One card per event; a schema-invalid answer is retried once."""
        for _ in range(2):
            result = self._request(
                self.synth_prompt,
                _structured_schema(SynthCard.model_json_schema()),
                SynthCard,
                "radar_card",
                self._untrusted(payload),
                SYNTH_OUTPUT_TOKENS,
                stage="synthesize",
                input_limit=RESEARCH_INPUT_TOKENS,
            )
            if result is not None or self.last_failure != "schema_error":
                break
        return result

    def concepts(self, rows):
        """Name new technical concepts in (event_id, title) rows.

        Sends up to CONCEPT_BATCHES calls of CONCEPT_TITLES numbered titles each.
        Returns event_id -> lowercase concept names; a failed batch adds nothing.
        """
        rows = list(rows)[: CONCEPT_TITLES * CONCEPT_BATCHES]
        found = {}
        for start in range(0, len(rows), CONCEPT_TITLES):
            batch = rows[start : start + CONCEPT_TITLES]
            for event_id, names in self._concept_batch(batch).items():
                tags = found.setdefault(event_id, [])
                tags.extend(name for name in names if name not in tags)
        return found

    def _concept_batch(self, rows):
        titles = [
            f"{number}. {' '.join(title.split())[:CONCEPT_TITLE_CHARS]}"
            for number, (_, title) in enumerate(rows, start=1)
        ]
        result = self._request(
            self.concept_prompt,
            _structured_schema(Concepts.model_json_schema()),
            Concepts,
            "radar_concepts",
            self._untrusted(titles),
            CONCEPT_OUTPUT_TOKENS,
            stage="concepts",
        )
        found = {}
        for concept in result.concepts if result else []:
            name = " ".join(concept.name.casefold().split())
            for number in concept.items:
                if 1 <= number <= len(rows):
                    tags = found.setdefault(rows[number - 1][0], [])
                    if name not in tags:
                        tags.append(name)
        return found

    def headline(self, cards):
        result = self._request(
            self.headline_prompt,
            _structured_schema(Headline.model_json_schema()),
            Headline,
            "radar_headline",
            self._untrusted([" ".join(card.title_ko.split())[:60] for card in cards]),
            HEADLINE_OUTPUT_TOKENS,
            stage="headline",
            is_headline=True,
        )
        return " ".join(result.headline_ko.split()) if result else None

    def _request(
        self,
        prompt,
        schema,
        contract,
        name,
        body,
        max_output_tokens,
        *,
        stage="evaluate",
        reserve_judgment=False,
        reserve_analysis=False,
        is_headline=False,
        input_limit=None,
    ):
        self.last_error = None
        self.last_budget_block = False
        self.last_failure = None
        model = self.config.model_for(stage)
        payload = {
            "model": model,
            "store": False,
            "instructions": prompt,
            "input": body,
            "max_output_tokens": max_output_tokens,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": name,
                    "strict": True,
                    "schema": schema,
                }
            },
        }
        size = len(json.dumps(payload, ensure_ascii=False).encode())
        input_estimate = size // BYTES_PER_TOKEN + 1024
        if input_estimate > (input_limit or self.config.max_input_tokens):
            self.last_failure = "schema_error"
            self.last_error = f"input_too_large:{input_estimate}"
            return None
        if self.eval_budget:
            # UTF-8 byte length bounds input tokens conservatively for evaluation.
            input_estimate = size + 1024
        estimate = self._cost(input_estimate, max_output_tokens, model=model)
        reserve = 0
        if not self.eval_budget:
            if not is_headline:
                reserve += self._cost(
                    HEADLINE_INPUT_TOKENS,
                    HEADLINE_OUTPUT_TOKENS,
                    model=self.config.model_for("headline"),
                )
            if reserve_judgment:
                reserve += self._cost(
                    self.config.max_input_tokens,
                    JUDGE_OUTPUT_TOKENS,
                    model=self.config.model_for("judge"),
                )
            if reserve_analysis:
                reserve += self.candidate_budget()[1]
        reservation = estimate + reserve
        budget = self.budget_state()
        if (
            budget.calls + 1 + reserve_judgment + 3 * reserve_analysis
            > self.config.max_calls
            or budget.estimated_usd + reservation > self.config.daily_budget_usd
        ):
            self.last_budget_block = True
            self.last_failure = "budget"
            return None
        before_input, before_output = budget.input_tokens, budget.output_tokens
        budget.calls += 1
        budget.estimated_usd += reservation
        write_json_atomic(self.path, budget.model_dump(mode="json"))

        cost = estimate
        try:
            response = self.post(payload, self.key)
            usage = response["usage"]
            input_tokens, output_tokens = usage["input_tokens"], usage["output_tokens"]
            if any(
                type(count) is not int or count < 0
                for count in (input_tokens, output_tokens)
            ):
                raise ModelError("invalid usage", "schema_error")
            self.last_usage = Usage(
                input_tokens=self.last_usage.input_tokens + input_tokens,
                output_tokens=self.last_usage.output_tokens + output_tokens,
            )
            budget.input_tokens += input_tokens
            budget.output_tokens += output_tokens
            cost = self._cost(input_tokens, output_tokens, model=model)
            if response.get("status") != "completed":
                raise ModelError("incomplete response", "schema_error")
            outputs = [
                content["text"]
                for message in response["output"]
                if message["type"] == "message"
                for content in message["content"]
                if content["type"] == "output_text"
            ]
            if len(outputs) != 1:
                raise ModelError("missing structured output", "schema_error")
            return contract.model_validate_json(outputs[0])
        except (ModelError, ValidationError, KeyError, TypeError) as exc:
            self.last_failure = (
                exc.kind if isinstance(exc, ModelError) else "schema_error"
            )
            self.last_error = (
                str(exc)
                if isinstance(exc, ModelError)
                else _validation_detail(exc)
                if isinstance(exc, ValidationError)
                else type(exc).__name__
            )
            return None
        finally:
            # Keep the estimate when the provider did not report usage.
            totals = self.usage_by_stage.setdefault(
                stage,
                {
                    "calls": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cost_usd": Decimal(0),
                },
            )
            totals["calls"] += 1
            totals["input_tokens"] += budget.input_tokens - before_input
            totals["output_tokens"] += budget.output_tokens - before_output
            totals["cost_usd"] += cost
            budget.estimated_usd += cost - reservation
            write_json_atomic(self.path, budget.model_dump(mode="json"))
