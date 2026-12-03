import http.client
import json
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, ValidationError

from .config import SCHEMA_VERSION
from .models import Contract, Count, EvalResult, Usage
from .queue import Failure
from .ranking import RANK_OUTPUT_TOKENS, RANK_PROMPT, RANK_TEXT_CHARS, Scores
from .research_cards import SynthCard
from .research_events import Clusters
from .storage import write_json_atomic
from .verify import VERSION, Support

MAX_OUTPUT_TOKENS = 1600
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
MAX_ARTICLE_BYTES = 12_000
MAX_RESPONSE_BYTES = 256_000
TOKEN_UNIT = Decimal(1_000_000)


class ModelConfig(Contract):
    model: str = Field(min_length=1)
    daily_budget_usd: Decimal = Field(ge=0, allow_inf_nan=False)
    input_usd_per_million: Decimal = Field(gt=0, allow_inf_nan=False)
    output_usd_per_million: Decimal = Field(gt=0, allow_inf_nan=False)
    max_calls: int = Field(default=101, ge=1, le=500)
    max_input_tokens: int = Field(default=20_000, ge=1)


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


class Drop(Contract):
    number: int
    reason_ko: str = Field(max_length=60)


class Screened(Contract):
    drop: list[Drop] = Field(max_length=100)
    must_read: list[int] = Field(max_length=30)


SCREEN_BATCH = 60
SCREEN_TEXT_CHARS = 220
SCREEN_OUTPUT_TOKENS = 2_000


class Headline(Contract):
    headline_ko: str = Field(min_length=1, max_length=30)


class BudgetState(Contract):
    date: str
    calls: Count = 0
    # Editorial calls use the same daily ledger as Research.  Keeping their count
    # separately makes the fixed Editorial ceiling survive process restarts.
    editorial_calls: Count = 0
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


def _trim_quotes(text, limit=200):
    # Quotes are verbatim spans, so a prefix stays verbatim; verify still checks support.
    try:
        answer = json.loads(text)
    except ValueError:
        return text
    claims = answer.get("claims") if isinstance(answer, dict) else None
    if not isinstance(claims, list):
        return text
    for claim in claims:
        quote = claim.get("evidence_quote") if isinstance(claim, dict) else None
        if isinstance(quote, str) and len(quote) > limit:
            cut = quote[:limit]
            claim["evidence_quote"] = (
                cut.rsplit(" ", 1)[0] if " " in cut else cut
            ).rstrip()
    return json.dumps(answer, ensure_ascii=False)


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
        self.prompt = (prompt_dir / "evaluate.md").read_text(encoding="utf-8")
        self.judge_prompt = (prompt_dir / "judge.md").read_text(encoding="utf-8")
        self.headline_prompt = (prompt_dir / "headline.md").read_text(encoding="utf-8")
        self.concept_prompt = (prompt_dir / "concepts.md").read_text(encoding="utf-8")
        self.screen_prompt = (prompt_dir / "screen.md").read_text(encoding="utf-8")
        self.rank_prompt = RANK_PROMPT.read_text(encoding="utf-8")
        self.cluster_prompt = (prompt_dir / "cluster.md").read_text(encoding="utf-8")
        self.synth_prompt = (prompt_dir / "synthesize.md").read_text(encoding="utf-8")
        self.schema = _structured_schema(EvalResult.model_json_schema())
        self.judge_schema = _structured_schema(Judgment.model_json_schema())
        version_inputs = [
            self.prompt,
            self.judge_prompt,
            config.model,
            SCHEMA_VERSION,
            self.schema,
            self.judge_schema,
            VERSION,
        ]
        self.version = sha256(json.dumps(version_inputs).encode()).hexdigest()[:8]
        self.usage_by_stage = {}
        self.verdicts = {}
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
        return BudgetState(date=self.day)

    def _cost(self, input_tokens, output_tokens):
        return (
            input_tokens * self.config.input_usd_per_million
            + output_tokens * self.config.output_usd_per_million
        ) / TOKEN_UNIT

    def candidate_budget(self):
        budget = self.budget_state()
        remaining = self.config.daily_budget_usd - budget.estimated_usd
        # Size the plan from the real payload ceiling, not max_input_tokens: the old
        # 2 x 20,000 token guess was about 8x the observed cost and starved the queue.
        overhead = len(self.prompt.encode()) + len(json.dumps(self.schema))
        evaluation = (MAX_ARTICLE_BYTES + overhead) // BYTES_PER_TOKEN
        estimate = self._cost(
            evaluation + JUDGE_INPUT_TOKENS, MAX_OUTPUT_TOKENS + JUDGE_OUTPUT_TOKENS
        )
        headline = self._cost(HEADLINE_INPUT_TOKENS, HEADLINE_OUTPUT_TOKENS)
        return (
            remaining,
            estimate,
            headline,
            max(0, (self.config.max_calls - budget.calls - 1) // 2),
        )

    def reserve_editorial(self, input_tokens, output_tokens, *, max_calls):
        """Reserve one bounded Editorial SDK call in the shared daily ledger.

        The reservation is deliberately retained when a provider fails before it
        reports usage.  This matches Research's conservative accounting and keeps
        the seven-call guard effective for the remainder of the run.
        """
        if any(
            type(value) is not int or value < 0
            for value in (input_tokens, output_tokens, max_calls)
        ):
            raise ValueError("editorial budget values must be non-negative integers")
        self.last_budget_block = False
        self.last_failure = None
        budget = self.budget_state()
        reservation = self._cost(input_tokens, output_tokens)
        if (
            budget.calls + 1 > self.config.max_calls
            or budget.editorial_calls + 1 > max_calls
            or budget.estimated_usd + reservation > self.config.daily_budget_usd
        ):
            self.last_budget_block = True
            self.last_failure = "budget"
            return None
        budget.calls += 1
        budget.editorial_calls += 1
        budget.estimated_usd += reservation
        write_json_atomic(self.path, budget.model_dump(mode="json"))
        return reservation

    def finish_editorial(
        self, reservation, role, *, input_tokens=None, output_tokens=None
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
            cost = self._cost(used_input, used_output)
            budget.input_tokens += used_input
            budget.output_tokens += used_output
            budget.estimated_usd += cost - reservation
            self.last_usage = Usage(input_tokens=used_input, output_tokens=used_output)
        totals = self.usage_by_stage.setdefault(
            f"editorial_{role}",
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

    def __call__(self, item, doc, *, corroboration=None):
        self.last_usage = Usage(input_tokens=0, output_tokens=0)
        docs = [doc, corroboration] if corroboration else [doc]
        sources = []
        for index, source in enumerate(docs):
            limit = MAX_ARTICLE_BYTES if len(docs) == 1 else (8_000, 4_000)[index]
            sources.append(
                {
                    "url": str(source.evidence.url),
                    "text": source.text.encode()[:limit].decode(errors="ignore"),
                }
            )
        return self._request(
            self.prompt,
            self.schema,
            EvalResult,
            "radar_evaluation",
            json.dumps(
                {
                    "title": item.title,
                    "url": str(doc.evidence.url),
                    "source": item.source_id,
                    "source_class": item.source_class,
                    "published_at": item.published_at.isoformat()
                    if item.published_at
                    else None,
                    "hn_points": item.metrics.hn_points,
                    "source_text": self._untrusted(sources),
                },
                ensure_ascii=False,
            ),
            MAX_OUTPUT_TOKENS,
            stage="evaluate",
            reserve_judgment=True,
        )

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
            self.last_failure = "schema_error"
            return None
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

    def screen(self, rows):
        """Return (event_id -> drop reason, must-read event_ids) for the rows.

        None when any batch fails, so the caller can keep the keyword rules.
        """
        dropped, must = {}, set()
        for start in range(0, len(rows), SCREEN_BATCH):
            batch = rows[start : start + SCREEN_BATCH]
            texts = [
                f"{number}. {' '.join(text.split())[:SCREEN_TEXT_CHARS]}"
                for number, (_, text) in enumerate(batch, start=1)
            ]
            result = self._request(
                self.screen_prompt,
                _structured_schema(Screened.model_json_schema()),
                Screened,
                "radar_screen",
                self._untrusted(texts),
                SCREEN_OUTPUT_TOKENS,
                stage="screen",
            )
            if result is None:
                return None
            for drop in result.drop:
                if 1 <= drop.number <= len(batch):
                    dropped[batch[drop.number - 1][0]] = drop.reason_ko
            must.update(
                batch[n - 1][0]
                for n in result.must_read
                if 1 <= n <= len(batch) and batch[n - 1][0] not in dropped
            )
            prompt_hash = sha256(self.screen_prompt.encode()).hexdigest()
            for event_id, _ in batch:
                verdict = (
                    "drop"
                    if event_id in dropped
                    else "must_read"
                    if event_id in must
                    else "keep"
                )
                self.verdicts[event_id] = (verdict, dropped.get(event_id), prompt_hash)
        return dropped, must

    def rank(self, rows, examples):
        result = self._request(
            self.rank_prompt,
            _structured_schema(Scores.model_json_schema()),
            Scores,
            "radar_ranking",
            self._untrusted(
                {
                    "examples": [
                        {"title": title, "label": label} for title, label in examples
                    ],
                    "candidates": [
                        {
                            "number": number,
                            "text": " ".join(text.split())[:RANK_TEXT_CHARS],
                            "source": source,
                        }
                        for number, (_, text, source) in enumerate(rows, start=1)
                    ],
                }
            ),
            RANK_OUTPUT_TOKENS,
            stage="rank",
            reserve_analysis=not self.eval_budget,
        )
        if result is None:
            return None
        by_number = {item.number: item.score for item in result.scores}
        if len(result.scores) != len(rows) or set(by_number) != set(
            range(1, len(rows) + 1)
        ):
            self.last_failure = "schema_error"
            return None
        return {row[0]: by_number[number] for number, row in enumerate(rows, start=1)}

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
        payload = {
            "model": self.config.model,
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
        estimate = self._cost(input_estimate, max_output_tokens)
        headline = self._cost(HEADLINE_INPUT_TOKENS, HEADLINE_OUTPUT_TOKENS)
        judgment = self._cost(self.config.max_input_tokens, JUDGE_OUTPUT_TOKENS)
        reserve = (0 if is_headline else headline) + (
            judgment if reserve_judgment else 0
        )
        if reserve_analysis:
            reserve += self.candidate_budget()[1]
        if self.eval_budget:
            # UTF-8 byte length bounds input tokens conservatively for evaluation.
            estimate = self._cost(size + 1024, max_output_tokens)
            reserve = 0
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
            cost = self._cost(input_tokens, output_tokens)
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
            text = _trim_quotes(outputs[0]) if contract is EvalResult else outputs[0]
            return contract.model_validate_json(text)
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
