"""Answers questions about the trip, calling tools when the plan isn't enough."""

import asyncio
import json
import logging
from datetime import date

import groq
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.runtime import Runtime

from src.agents.prompts import CONCIERGE
from src.agents.state import Context, TripState, report_usage, step
from src.core.llm import BUSY, AgentError, Tier, chat_model, usage_of
from src.services import toolbox

log = logging.getLogger(__name__)
MAX_TOOL_ROUNDS = 3


def trip_text(plan: dict | None) -> str:
    if not plan:
        return "(no trip planned yet)"
    budget = plan["budget"]
    lines = [
        plan["title"],
        f"{plan['brief']['travelers']} travelling from {plan['brief']['start_date']}",
        f"Estimated total {budget['total']} {budget['currency']}: "
        + ", ".join(f"{x['label']} {x['amount']}" for x in budget["lines"]),
        "Stays: " + ", ".join(s["name"] for s in plan["stays"]),
        f"Flights: {json.dumps(plan['flights'])}",
    ]
    # Worked out here because small models quote the daytime high when asked about evenings.
    for stop in plan["stops"]:
        lows = [d["weather"]["lo"] for d in plan["days"] if d["stop"] == stop["stop"] and d["weather"]]
        if lows:
            lines.append(f"Late evenings in {stop['city']}: about {min(lows)} to {max(lows)}C")
    for day in plan["days"]:
        w = day["weather"]
        sky = f" (low {w['lo']}C, high {w['hi']}C, rain {w['rain_mm']}mm)" if w else ""
        city = plan["stops"][day["stop"] - 1]["city"]
        lines.append(f"Day {day['day']} {day['date']} {city}{sky}: {day['theme']}")
        lines += [f"  {i['time']} {i['title']}. {i['detail'][:120]}" for i in day["items"]]
    lines += ["Packing: " + ", ".join(plan["packing"]), "Tips: " + " ".join(plan["tips"])]
    return "\n".join(lines)


def _tools(ctx: Context, today: date) -> dict[str, StructuredTool]:
    async def find_places(city: str, kind: str, country_code: str | None = None) -> str:
        """List real places in a city. kind is 'see', 'eat' or 'do'."""
        return json.dumps(await toolbox.find_places(ctx.web, city, kind, country_code))

    async def get_weather(city: str, start_date: str, days: int = 3) -> str:
        """Forecast, or typical weather for dates far ahead. start_date is YYYY-MM-DD."""
        return json.dumps(await toolbox.get_weather(ctx.web, city, start_date, days, today))

    async def convert_currency(amount: float, from_currency: str, to_currency: str) -> str:
        """Convert money at the latest daily rate."""
        return json.dumps(await toolbox.convert_currency(ctx.web, amount, from_currency, to_currency))

    async def search_web(query: str) -> str:
        """Search the web for current facts such as opening hours, visas, events and closures."""
        return json.dumps(await toolbox.search_web(ctx.web, ctx.tavily_api_key, query))

    functions = [find_places, get_weather, convert_currency]
    if ctx.tavily_api_key:
        functions.append(search_web)
    return {f.__name__: StructuredTool.from_function(coroutine=f) for f in functions}


TOOL_LABELS = {
    "find_places": "Looking up places",
    "get_weather": "Checking the weather",
    "convert_currency": "Converting currency",
    "search_web": "Searching the web",
}


async def concierge(state: TripState, runtime: Runtime[Context]) -> dict:
    ctx = runtime.context
    tools = _tools(ctx, date.fromisoformat(state["today"]))
    messages = [SystemMessage(CONCIERGE.format(today=state["today"], trip=trip_text(state.get("plan"))))]
    for turn in state["history"][-7:-1]:
        kind = HumanMessage if turn["role"] == "user" else AIMessage
        messages.append(kind(turn["text"][:1500]))
    messages.append(HumanMessage(state["message"]))

    async def run_tool(call: dict, key: str) -> ToolMessage:
        async with step(runtime, key, TOOL_LABELS.get(call["name"], "Using a tool")) as info:
            info.detail = ", ".join(str(v) for v in call["args"].values() if v)[:80]
            try:
                content = await tools[call["name"]].ainvoke(call["args"])
            except Exception as error:
                log.warning("Tool %s failed: %s", call["name"], type(error).__name__)
                content = "This tool failed. Answer without it and say what you couldn't check."
        return ToolMessage(content[:5000], tool_call_id=call["id"])

    text = ""
    tier: Tier = "fast"
    for round_number in range(MAX_TOOL_ROUNDS + 1):
        # The last round has no tools, so the loop always ends in an answer.
        last = round_number == MAX_TOOL_ROUNDS
        reply, use_tools = None, not last
        while reply is None:
            model = chat_model(tier, ctx.groq_api_key, 2000, 0 if tier == "fast" else 4)
            try:
                async for chunk in (
                    model.bind_tools(list(tools.values())) if use_tools else model
                ).astream(messages):
                    if chunk.text:
                        runtime.stream_writer({"type": "token", "text": chunk.text})
                    reply = chunk if reply is None else reply + chunk
                break
            except BUSY as error:
                if reply is not None or tier == "planner":
                    raise
                log.warning("Fast model is busy (%s), answering with the planner", type(error).__name__)
                tier = "planner"
            except groq.BadRequestError as error:
                if reply is not None or not use_tools:
                    raise
                # Small models sometimes emit a malformed tool call; answer without tools instead.
                log.warning("Tool calling failed, answering directly: %s", str(error)[:200])
                use_tools = False
        if reply is None:
            break
        report_usage(runtime, usage_of(reply))
        text += reply.text
        if last or not reply.tool_calls:
            break
        messages.append(AIMessage(reply.text, tool_calls=reply.tool_calls))
        messages += await asyncio.gather(
            *(run_tool(c, f"tool{round_number}-{n}") for n, c in enumerate(reply.tool_calls))
        )
    if not text.strip():
        raise AgentError("The AI returned an empty answer. Please retry.", "bad_output")
    return {"history": [{"role": "assistant", "text": text.strip()}]}
