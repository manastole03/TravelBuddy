"""
Four researchers that run in parallel.

Each one fingerprints its inputs, so a follow-up only redoes the work it
actually affects. A failed source leaves a noted gap; it never fails the trip.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date
from zlib import crc32

from langgraph.runtime import Runtime

from src.agents.state import Context, TripState, step
from src.services.flights import flights_for
from src.services.places import places_for, shortlist, web_search
from src.services.stays import stays_for
from src.services.weather import weather_for

log = logging.getLogger(__name__)


def stable_id(prefix: str, spot: dict) -> str:
    """The same place keeps its id across re-research, so an earlier draft still points at it."""
    key = f"{spot['name']}{spot['lat']:.3f}"
    return f"{prefix}{crc32(key.encode()) % 100_000:05d}"


async def _research(
    state: TripState, runtime: Runtime[Context], *, name: str, label: str, inputs: list,
    empty, work: Callable[[], Awaitable], describe: Callable,
) -> dict:  # fmt: skip
    async with step(runtime, name, label) as info:
        fingerprint = json.dumps(inputs, default=str)
        if state.get("fingerprints", {}).get(name) == fingerprint:
            info.detail = "Unchanged, reusing earlier research"
            return {}
        try:
            result = await work()
        except Exception as error:
            log.warning("%s research failed: %r", name, error)
            info.detail = "Source unavailable, planning without it"
            return {name: empty, "gaps": {name: info.detail}, "fingerprints": {name: ""}}
        info.detail = describe(result)
        return {name: result, "fingerprints": {name: fingerprint}, "gaps": {name: ""}}


def _where(state: TripState) -> list:
    return [(s["lat"], s["lon"]) for s in state["stops"]]


async def flights(state: TripState, runtime: Runtime[Context]) -> dict:
    ctx, brief, stops, origin = runtime.context, state["brief"], state["stops"], state["origin"]

    async def work():
        if not origin:
            return None
        return await flights_for(
            ctx.web, origin, stops[0], stops[-1], date.fromisoformat(brief["start_date"]),
            brief["days"], brief["currency"], ctx.aviationstack_api_key,
        )  # fmt: skip

    def describe(result):
        if not result:
            return "No departure city given"
        if result["mode"] == "ground":
            return f"{result['km']} km, better by train or road"
        return f"{result['from']['iata']} to {result['to']['iata']}, about {result['hours']} h"

    return await _research(
        state, runtime, name="flights", label="Working out how to get there",
        inputs=[origin, _where(state), brief["start_date"], brief["days"], brief["currency"]],
        empty=None, work=work, describe=describe,
    )  # fmt: skip


async def stays(state: TripState, runtime: Runtime[Context]) -> dict:
    web, comfort = runtime.context.web, state["brief"]["comfort"]

    async def one(stop: dict) -> list[dict]:
        found = await stays_for(web, stop, comfort, None)
        if not found:
            found = await stays_for(web, stop, comfort, await places_for(web, stop))
        limit = 8 if len(state["stops"]) == 1 else 5
        return [
            {**hotel, "id": stable_id("h", hotel), "stop": stop["stop"]} for hotel in found[:limit]
        ]

    async def work():
        return sum(await asyncio.gather(*(one(s) for s in state["stops"])), [])

    return await _research(
        state, runtime, name="stays", label="Looking for places to stay",
        inputs=[_where(state), comfort], empty=[], work=work,
        describe=lambda r: f"{len(r)} matching your comfort level" if r else "None listed nearby",
    )  # fmt: skip


async def weather(state: TripState, runtime: Runtime[Context]) -> dict:
    web, today = runtime.context.web, date.fromisoformat(state["today"])

    async def work():
        results = await asyncio.gather(
            *(
                weather_for(web, s, date.fromisoformat(s["start_date"]), s["days"], today)
                for s in state["stops"]
            )
        )
        return [{**r, "stop": s["stop"]} for r, s in zip(results, state["stops"], strict=True)]

    def describe(result):
        days = [d for r in result for d in r["days"]]
        if not days:
            return "No data for these dates"
        kind = "Forecast" if all(r["kind"] == "forecast" for r in result) else "Usually"
        return f"{kind} {min(d['lo'] for d in days)}° to {max(d['hi'] for d in days)}°C"

    # A trip inside the forecast window is refreshed daily; one far away is not.
    near = (date.fromisoformat(state["brief"]["start_date"]) - today).days <= 16
    return await _research(
        state, runtime, name="weather", label="Checking the weather",
        inputs=[[(s["lat"], s["lon"], s["start_date"], s["days"]) for s in state["stops"]],
                state["today"] if near else None],
        empty=[], work=work, describe=describe,
    )  # fmt: skip


async def places(state: TripState, runtime: Runtime[Context]) -> dict:
    ctx, brief = runtime.context, state["brief"]
    solo = len(state["stops"]) == 1

    async def one(stop: dict) -> list[dict]:
        found = await places_for(ctx.web, stop)
        # More days need more candidates, but the prompt has to fit small token limits.
        see = min(12 + stop["days"] * 2, 28) if solo else min(8 + stop["days"] * 2, 16)
        eat = min(4 + stop["days"], 12) if solo else min(3 + stop["days"], 7)
        picked = shortlist(found, stop, see, eat, 5 if solo else 3)
        return [
            {**p, "id": stable_id("p", p), "stop": stop["stop"]} for p in picked
        ]

    async def on_the_web(stop: dict) -> list[dict]:
        if not ctx.tavily_api_key:
            return []
        month = date.fromisoformat(stop["start_date"]).strftime("%B %Y")
        query = f"{stop['city']} {', '.join(brief['interests'][:3])} events and tips {month}"
        try:
            results = await web_search(ctx.web, ctx.tavily_api_key, query)
        except Exception as error:
            log.warning("Web search failed: %s", type(error).__name__)
            return []
        return [{"kind": "web", "stop": stop["stop"], **r} for r in results]

    async def work():
        jobs = [f(s) for s in state["stops"] for f in (one, on_the_web)]
        return sum(await asyncio.gather(*jobs), [])

    return await _research(
        state, runtime, name="places", label="Finding sights and food",
        inputs=[[(s["lat"], s["lon"], s["days"]) for s in state["stops"]],
                brief["interests"] if ctx.tavily_api_key else None],
        empty=[], work=work,
        describe=lambda r: f"{sum(p['kind'] != 'web' for p in r)} real places shortlisted",
    )  # fmt: skip
