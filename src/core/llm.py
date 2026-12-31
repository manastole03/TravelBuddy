"""Groq access: schema-enforced output, streaming, usage and readable errors."""

import asyncio
import json
import logging
from collections.abc import Callable
from functools import lru_cache
from typing import Literal

import groq
from langchain_core.messages import BaseMessage, SystemMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError

from src.core.settings import get_settings

log = logging.getLogger(__name__)
Tier = Literal["fast", "planner"]


class AgentError(Exception):
    """A failure with a message that is safe and useful to show to the user."""

    def __init__(self, message: str, code: str = "agent_error", retryable: bool = True):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class Incomplete(AgentError):
    """Valid output that doesn't cover everything that was asked for."""


@lru_cache(maxsize=64)
def _model(name: str, api_key: str, max_tokens: int, effort: str, retries: int) -> ChatGroq:
    extra = {"reasoning_effort": effort} if name.startswith("openai/gpt-oss") else {}
    return ChatGroq(
        model=name,
        api_key=api_key,
        base_url=get_settings().groq_base_url,
        temperature=0.3,
        max_tokens=max_tokens,
        timeout=90,
        max_retries=retries,  # the SDK honours Retry-After on 429
        **extra,
    )


def chat_model(tier: Tier, api_key: str, max_tokens: int, retries: int = 4) -> ChatGroq:
    settings = get_settings()
    if tier == "planner":
        return _model(settings.groq_planner_model, api_key, max_tokens, "low", retries)
    return _model(settings.groq_model, api_key, max_tokens, "low", retries)


def explain(error: Exception) -> AgentError:
    if isinstance(error, AgentError):
        return error
    if isinstance(error, groq.AuthenticationError):
        return AgentError("Groq rejected the API key. Check it in Settings.", "bad_key", False)
    if isinstance(error, groq.RateLimitError) and retry_after(error) > LONGEST_WAIT:
        return AgentError(
            "Today's free AI quota is used up. To carry on now, add your own free Groq key in "
            "Settings. Otherwise, try again later.",
            "daily_limit",
        )
    if isinstance(error, groq.RateLimitError):
        return AgentError(
            "Groq's rate limit was reached. Wait a minute, then retry to continue "
            "from where this stopped.",
            "rate_limited",
        )
    if isinstance(error, groq.NotFoundError):
        return AgentError(
            "The configured Groq model isn't available to this key. Set GROQ_MODEL and "
            "GROQ_PLANNER_MODEL to models your account can use.",
            "bad_model",
            False,
        )
    if isinstance(error, groq.APIStatusError) and error.status_code == 413:
        return AgentError(
            "This trip is too large for your Groq plan's token limit. Try fewer days or stops.",
            "too_large",
            False,
        )
    if isinstance(error, (groq.APIConnectionError, groq.InternalServerError)):
        return AgentError("Groq couldn't be reached. Retry in a moment.", "unreachable")
    return AgentError("Something went wrong while planning. Retry to continue.", "internal")


def usage_of(message: BaseMessage | None) -> dict[str, int]:
    usage = getattr(message, "usage_metadata", None) or {}
    return {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0)}


async def structured[T: BaseModel](
    schema: type[T],
    messages: list[BaseMessage],
    *,
    tier: Tier,
    api_key: str,
    max_tokens: int,
    on_wait: Callable[[str], None] = lambda _: None,
    complete: Callable[[T], bool] = lambda _: True,
) -> tuple[T, dict[str, int]]:
    """
    Ask for output matching `schema`.

    Groq counts limits per model, by the minute and by the day, so when one model is
    busy the other usually has room. If both fail, wait for whichever frees up first.
    An answer that is not `complete` counts as a failure too: models sometimes stop early.
    """
    max_tokens = fit_output(messages, schema, max_tokens)

    async def ask(tier: Tier, retries: int, strict_only: bool = False) -> tuple[T, dict[str, int]]:
        model = chat_model(tier, api_key, max_tokens, retries)
        result, usage = await _structured(schema, messages, model, strict_only)
        if not complete(result):
            raise Incomplete("The AI left out part of the plan. Retry to continue.", "incomplete")
        return result, usage

    other: Tier = "planner" if tier == "fast" else "fast"
    try:
        return await ask(tier, 0)
    except (*BUSY, Incomplete) as error:
        log.warning("%s model didn't deliver (%s), trying the other", tier, type(error).__name__)
        pause = retry_after(error)
    try:
        return await ask(other, 0, strict_only=True)
    except (*BUSY, AgentError) as error:
        second = retry_after(error)
        log.warning(
            "%s model couldn't do it either (%s); waits are %.0fs and %.0fs",
            other, type(error).__name__, pause, second,
        )  # fmt: skip
        # Go back to the model meant for the job, unless the other is free much sooner.
        if second < pause and (isinstance(error, BUSY) or pause > LONGEST_WAIT):
            tier, pause = other, second
        if pause > LONGEST_WAIT:
            raise
    on_wait("Waiting for Groq's per-minute limit to reset")
    await asyncio.sleep(pause)
    return await ask(tier, 4)


BUSY = (groq.RateLimitError, groq.APIConnectionError, groq.InternalServerError)
LONGEST_WAIT = 90  # seconds; a per-minute limit clears within this, a daily one doesn't


def retry_after(error: Exception) -> float:
    headers = error.response.headers if isinstance(error, groq.APIStatusError) else {}
    try:
        return float(headers.get("retry-after", 2)) + 0.5
    except ValueError:
        return 30


def fit_output(messages: list[BaseMessage], schema: type[BaseModel], wanted: int) -> int:
    """Groq rejects a request whose prompt plus reserved output exceeds the per-minute limit."""
    chars = sum(len(m.content) for m in messages) + len(json.dumps(schema.model_json_schema()))
    room = get_settings().groq_request_tokens - int(chars / 3.3) - 200
    return max(min(wanted, room), 1200)


async def _structured[T: BaseModel](
    schema: type[T], messages: list[BaseMessage], model: ChatGroq, strict_only: bool = False
) -> tuple[T, dict[str, int]]:
    """Strict JSON-schema decoding, then one plain-JSON attempt that is shown the schema."""
    try:
        result = await model.with_structured_output(
            schema, method="json_schema", strict=True, include_raw=True
        ).ainvoke(messages)
        if result["parsed"] is not None:
            return result["parsed"], usage_of(result["raw"])
        problem = str(result["parsing_error"])
    except groq.BadRequestError as error:
        problem = str(error)
    if "max completion tokens" in problem:
        raise AgentError("This part of the plan was too long to write. Try fewer days.", "too_large")
    if strict_only:
        raise AgentError("The AI returned an unusable answer. Please retry.", "bad_output")
    log.warning("Strict output failed for %s, falling back: %s", schema.__name__, problem[:300])

    instruction = SystemMessage(
        "Reply with one JSON object only, matching this JSON schema:\n"
        + json.dumps(schema.model_json_schema())
    )
    try:
        raw = await model.bind(response_format={"type": "json_object"}).ainvoke(
            [*messages, instruction]
        )
        return schema.model_validate_json(raw.content), usage_of(raw)
    except (ValidationError, groq.BadRequestError) as error:
        log.error("Fallback output failed for %s: %s", schema.__name__, str(error)[:300])
        raise AgentError("The AI returned an unusable answer. Please retry.", "bad_output") from error
