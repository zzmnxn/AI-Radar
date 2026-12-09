"""Narrow, budgeted boundary around the OpenAI Agents SDK for Editorial shadow runs."""

import asyncio
import json

from ..llm import BYTES_PER_TOKEN, ModelError, _structured_schema

EDITORIAL_SDK_VERSION = "0.26.2"
EDITORIAL_MAX_INPUT_TOKENS = 12_000
EDITORIAL_MAX_OUTPUT_TOKENS = 1_600
CHIEF_MAX_OUTPUT_TOKENS = 4_000
EDITORIAL_TIMEOUT_SECONDS = 60.0


def _input_tokens(instructions: str, payload: dict[str, object]) -> int:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (len(instructions.encode()) + len(body.encode())) // BYTES_PER_TOKEN + 1024


def _usage(result) -> tuple[int | None, int | None]:
    usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    if all(
        type(value) is int and value >= 0 for value in (input_tokens, output_tokens)
    ):
        return input_tokens, output_tokens
    return None, None


def _failure_kind(exc: Exception) -> str:
    """Translate SDK/provider failures to the Editorial report vocabulary."""
    name = type(exc).__name__
    if name == "ModelRefusalError":
        return "refusal"
    if name in {"ModelTimeoutError", "APITimeoutError", "TimeoutError"}:
        return "timeout"
    if name == "RateLimitError":
        return "rate_limited"
    if name in {"ModelBehaviorError", "ValidationError"}:
        return "schema_invalid"
    return "api_error"


def sdk_available() -> bool:
    try:
        import agents
        import openai  # noqa: F401
    except ImportError:
        return False
    return agents.__version__ == EDITORIAL_SDK_VERSION


def require_sdk() -> None:
    if not sdk_available():
        raise RuntimeError(
            f"Editorial SDK {EDITORIAL_SDK_VERSION} is unavailable. "
            "Install the editorial extra."
        )


def _editorial_output_schema(output_type):
    """Keep Pydantic validation while sending only Structured Outputs keywords."""
    from agents.agent_output import AgentOutputSchema, AgentOutputSchemaBase

    class EditorialOutputSchema(AgentOutputSchemaBase):
        def __init__(self, contract):
            self.delegate = AgentOutputSchema(contract)
            self.schema = _structured_schema(self.delegate.json_schema())

        def is_plain_text(self):
            return False

        def name(self):
            return self.delegate.name()

        def json_schema(self):
            return self.schema

        def is_strict_json_schema(self):
            return True

        def validate_json(self, json_str):
            return self.delegate.validate_json(json_str)

    return EditorialOutputSchema(output_type)


def _run_sdk(
    evaluator, role, instructions, payload, output_type, *, model, max_output_tokens
):
    """Run one stateless, no-tool Agents SDK invocation.

    This small seam is intentionally replaceable in offline tests.  It prevents
    tests from importing the SDK or creating an HTTP client.
    """
    from agents import Agent, ModelSettings, OpenAIProvider, RunConfig, Runner
    from openai import AsyncOpenAI

    async def run():
        async with AsyncOpenAI(api_key=evaluator.key, max_retries=0) as client:
            agent = Agent(
                name=f"Radar {role.title()}",
                instructions=instructions,
                model=model,
                output_type=_editorial_output_schema(output_type),
                model_settings=ModelSettings(
                    max_tokens=max_output_tokens,
                    timeout=EDITORIAL_TIMEOUT_SECONDS,
                    store=False,
                ),
            )
            return await Runner.run(
                agent,
                json.dumps(payload, ensure_ascii=False),
                max_turns=1,
                run_config=RunConfig(
                    model_provider=OpenAIProvider(openai_client=client),
                    tracing_disabled=True,
                ),
            )

    return asyncio.run(run())


def call_agent(evaluator, role, instructions, payload, output_type, *, lane="daily"):
    """Return a schema-validated Agent answer, or ``None`` after a bounded failure."""
    if role not in {"curator", "chief", "editor"}:
        raise ValueError("role must be curator, chief, or editor")
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dictionary")
    require_sdk()
    input_tokens = _input_tokens(instructions, payload)
    if input_tokens > EDITORIAL_MAX_INPUT_TOKENS:
        evaluator.last_failure = "input_too_large"
        evaluator.last_error = f"input_too_large:{input_tokens}"
        return None
    model = evaluator.config.model_for("chief" if role == "curator" else role)
    max_output_tokens = (
        EDITORIAL_MAX_OUTPUT_TOKENS if role == "editor" else CHIEF_MAX_OUTPUT_TOKENS
    )
    try:
        reservation = evaluator.reserve_editorial(
            input_tokens, max_output_tokens, lane=lane, model=model
        )
    except ModelError:
        return None
    if reservation is None:
        return None
    evaluator.last_usage = evaluator.last_usage.model_copy(
        update={"input_tokens": 0, "output_tokens": 0}
    )
    input_used = output_used = None
    try:
        result = _run_sdk(
            evaluator,
            role,
            instructions,
            payload,
            output_type,
            model=model,
            max_output_tokens=max_output_tokens,
        )
        input_used, output_used = _usage(result)
        if getattr(result, "final_output", None) in (None, ""):
            evaluator.last_failure = "empty_output"
            evaluator.last_error = "empty_output"
            return None
        return output_type.model_validate(result.final_output)
    except Exception as exc:  # noqa: BLE001 - SDK/provider exception hierarchy is open-ended.
        # Do not put source text or provider response bodies into the run report.
        evaluator.last_failure = _failure_kind(exc)
        evaluator.last_error = type(exc).__name__
        return None
    finally:
        evaluator.finish_editorial(
            reservation,
            role,
            model=model,
            lane=lane,
            input_tokens=input_used,
            output_tokens=output_used,
        )
