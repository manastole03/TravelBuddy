"""Runs the graph for one message and turns it into a stream of events."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

from src.agents.state import Context
from src.core.llm import AgentError, explain
from src.core.settings import get_settings
from src.storage.trips import TripStore

log = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 14
POLL_SECONDS = 2


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


class Runner:
    def __init__(self, graph: Any, trips: TripStore):
        self._graph, self._trips = graph, trips

    async def reserve(self, trip_id: str) -> bool:
        """Claim a trip so two tabs can't run it at once. Released when the run ends."""
        return await self._trips.claim(trip_id, get_settings().run_timeout_seconds + 30)

    async def stream(
        self, trip_id: str, message: str | None, context: Context
    ) -> AsyncIterator[str]:
        """
        Yield server-sent events. `message=None` resumes an interrupted run from
        its last completed step. Closing the stream cancels the work, and so does
        a stop request, for hosts that don't tell us when the browser has left.
        """
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        task = asyncio.create_task(self._run(trip_id, message, context, queue))
        quiet = 0
        try:
            yield sse({"type": "started", "trip_id": trip_id})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), POLL_SECONDS)
                except TimeoutError:
                    if await self._trips.stop_requested(trip_id):
                        return
                    quiet += POLL_SECONDS
                    if quiet >= HEARTBEAT_SECONDS:
                        quiet = 0
                        yield ": keep-alive\n\n"
                    continue
                if event is None:
                    return
                yield sse(event)
        finally:
            if not task.done():
                task.cancel()
                # Wait for the save: a serverless host may freeze as soon as we return.
                await asyncio.shield(asyncio.wait({task}, timeout=10))

    async def _run(self, trip_id, message, context, queue) -> None:
        config = {"configurable": {"thread_id": trip_id}, "recursion_limit": 50}
        usage, began = {"input": 0, "output": 0}, time.monotonic()
        failure: AgentError | None = None
        try:
            try:
                inputs = None
                if message is not None:
                    inputs = {"message": message, "today": date.today().isoformat()}
                async with asyncio.timeout(get_settings().run_timeout_seconds):
                    async for event in self._graph.astream(
                        inputs, config, context=context, stream_mode="custom", durability="sync"
                    ):
                        if event["type"] == "usage":
                            usage = {k: usage[k] + event[k] for k in usage}
                        else:
                            queue.put_nowait(event)
            except TimeoutError:
                failure = AgentError("This took too long. Retry to continue from here.", "timeout")
            except Exception as error:
                failure = explain(error)
                log.log(
                    logging.ERROR if failure.code == "internal" else logging.WARNING,
                    "Run failed for %s: %s", trip_id, type(error).__name__,
                    exc_info=failure.code == "internal",
                )  # fmt: skip
            snapshot = await self._save(trip_id, config, failure)
            seconds = round(time.monotonic() - began, 1)
            log.info("Run %s finished in %ss, tokens %s", trip_id, seconds, usage)
            queue.put_nowait({"type": "trip", "snapshot": snapshot})
            if failure:
                queue.put_nowait(
                    {"type": "error", "message": str(failure), "code": failure.code,
                     "retryable": failure.retryable}
                )  # fmt: skip
            queue.put_nowait({"type": "done", "seconds": seconds, "tokens": sum(usage.values())})
        except asyncio.CancelledError:
            # Stopped by the user: keep whatever was finished so it can be resumed.
            await asyncio.shield(self._save(trip_id, config, AgentError("Stopped.", "stopped")))
            raise
        except Exception:
            log.exception("Could not save run %s", trip_id)
            queue.put_nowait(
                {"type": "error", "message": "Your trip couldn't be saved. Please retry.",
                 "code": "storage", "retryable": True}
            )  # fmt: skip
        finally:
            await self._trips.release(trip_id)
            queue.put_nowait(None)

    async def _save(self, trip_id: str, config: dict, failure: AgentError | None) -> dict:
        state = await self._graph.aget_state(config)
        values = state.values
        plan = values.get("plan")
        snapshot = {
            "plan": plan,
            "messages": values.get("history", []),
            "resumable": bool(failure and failure.retryable and state.next),
        }
        await self._trips.save(trip_id, plan["title"] if plan else None, snapshot)
        return snapshot
