"""What flows through the graph, and what each run is given."""

import operator
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from langgraph.runtime import Runtime

from src.services.http import Web


@dataclass
class Context:
    """Per-run dependencies. LangGraph never checkpoints this, so keys stay out of the database."""

    groq_api_key: str
    web: Web
    tavily_api_key: str | None = None
    aviationstack_api_key: str | None = None


class TripState(TypedDict, total=False):
    message: str
    today: str
    action: str
    history: Annotated[list[dict], operator.add]
    brief: dict
    change_days: list[int]  # days a revision may touch; empty means any
    stops: list[dict]
    origin: dict | None
    # Research, plus the fingerprint of the inputs that produced each piece.
    flights: dict | None
    stays: list[dict]
    weather: list[dict]
    places: list[dict]
    fingerprints: Annotated[dict[str, str], operator.or_]
    gaps: Annotated[dict[str, str], operator.or_]
    # Drafting
    draft: dict
    parts: list[dict]  # finished stretches of a long trip still being written
    writing: bool
    attempt: int
    issues: list[str]
    candidate: dict | None  # the first attempt, kept in case the second is worse
    plan: dict | None


class Step:
    detail = ""
    emit: Callable[[str], None]

    def note(self, detail: str) -> None:
        """Show progress while the step is still running."""
        self.detail = detail
        self.emit("running")


@asynccontextmanager
async def step(runtime: Runtime[Context], id: str, label: str):
    """Report a unit of work to the browser as it starts, finishes or fails."""
    info, began = Step(), time.monotonic()

    def emit(status: str) -> None:
        runtime.stream_writer(
            {
                "type": "step",
                "id": id,
                "label": label,
                "status": status,
                "detail": info.detail,
                "ms": round((time.monotonic() - began) * 1000),
            }
        )

    info.emit = emit
    emit("running")
    try:
        yield info
    except BaseException:
        emit("failed")
        raise
    emit("done")


def report_usage(runtime: Runtime[Context], usage: dict[str, int]) -> None:
    runtime.stream_writer({"type": "usage", **usage})


def history_text(history: list[dict[str, Any]], limit: int = 8) -> str:
    return "\n".join(f"{m['role']}: {m['text'][:600]}" for m in history[-limit:]) or "(none)"
