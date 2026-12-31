"""Understand the message, then pin every stop to a real place on the map."""

import asyncio
import json
import logging
import re
from datetime import date, timedelta

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.runtime import Runtime

from src.agents.prompts import INTAKE
from src.agents.state import Context, TripState, history_text, report_usage, step
from src.core.llm import structured
from src.core.settings import get_settings
from src.domain.models import Intake
from src.services.geo import find_city

log = logging.getLogger(__name__)

ASK_WHERE = "Where would you like to go? A city, a country or just the kind of place is enough."


def tidy_brief(brief: dict, today: date, max_days: int) -> dict:
    """Enforce in code the limits a prompt can only ask for."""
    notes = [a for a in brief["assumptions"] if a.strip()][:6]
    stops, seen, used = [], {}, 0
    for stop in brief["stops"][:4]:
        days = min(max(stop["days"], 1), max_days - used)
        if days <= 0 or not stop["city"].strip():
            continue
        used += days
        key = (stop["city"].strip().lower(), stop["country_code"].upper())
        if key in seen:
            # Places, hotels and costs are looked up per city, so each city is one stop.
            seen[key]["days"] += days
            notes.append(f"Your days in {stop['city']} are together, not split into two visits.")
        else:
            seen[key] = {**stop, "days": days}
            stops.append(seen[key])
    if sum(max(s["days"], 1) for s in brief["stops"]) > used:
        notes.append(f"Trimmed to {used} days, the longest trip supported.")
    try:
        start = date.fromisoformat(brief["start_date"] or "")
    except ValueError:
        start = None
    # Models often answer "September" with this year's, even once it has passed.
    rolled = bool(start and start < today)
    while start and start < today:
        try:
            start = start.replace(year=start.year + 1)
        except ValueError:  # 29 February
            start = start.replace(year=start.year + 1, day=28)
    if rolled:
        notes = [n for n in notes if not re.search(r"\b20\d\d\b", n)]
        notes.append(f"No year given, so this starts on {start:%d %B %Y}.")
    if start is None or start < today or start > today + timedelta(days=730):
        start = today + timedelta(days=42)
        notes.append(f"Dates weren't usable, so this starts on {start:%d %B %Y}.")
    budget = brief["budget_total"]
    return {
        **brief,
        "stops": stops,
        "start_date": start.isoformat(),
        "days": used,
        "travelers": min(max(brief["travelers"], 1), 20),
        "budget_total": budget if budget and budget > 0 else None,
        "currency": (brief["currency"] or "USD").strip().upper()[:3],
        "assumptions": notes,
    }


def day_list(plan: dict | None) -> str:
    """Number the days for the model. Left to count across cities, it mixes up which day is last."""
    if not plan:
        return ""
    cities = {s["stop"]: s["city"] for s in plan["stops"]}
    lines = [
        f"Day {d['day']}: {date.fromisoformat(d['date']):%A %d %B}, {cities[d['stop']]}, "
        + "; ".join(i["title"] for i in d["items"])
        for d in plan["days"]
    ]
    lines[-1] = lines[-1].replace(":", " (the last day):", 1)
    return "\n\nDays of the current trip:\n" + "\n".join(lines)


async def intake(state: TripState, runtime: Runtime[Context]) -> dict:
    today = date.fromisoformat(state["today"])
    max_days = get_settings().max_trip_days
    async with step(runtime, "intake", "Reading your request") as info:
        current = json.dumps(state["brief"]) if state.get("plan") else "none, no plan exists yet"
        result, usage = await structured(
            Intake,
            [
                SystemMessage(INTAKE.format(today=today.strftime("%A %d %B %Y"), max_days=max_days)),
                HumanMessage(
                    f"Current brief: {current}{day_list(state.get('plan'))}\n\nConversation so far:\n"
                    f"{history_text(state.get('history', []))}\n\nNew message:\n{state['message']}"
                ),
            ],
            tier="fast",
            api_key=runtime.context.groq_api_key,
            max_tokens=3000,
        )
        report_usage(runtime, usage)
        action = result.action
        if action == "revise" and not state.get("plan"):
            action = "plan"
        user_turn = {"role": "user", "text": state["message"]}
        reset = {"attempt": 0, "issues": [], "candidate": None, "parts": [], "writing": False,
                 "change_days": []}  # fmt: skip

        if action in ("plan", "revise") and result.brief:
            brief = tidy_brief(result.brief.model_dump(), today, max_days)
            if brief["stops"]:
                info.detail = " → ".join(s["city"] for s in brief["stops"]) + f", {brief['days']} days"
                asked = result.change_days if action == "revise" else []
                scope = sorted({d for d in asked if 1 <= d <= brief["days"]})
                return {
                    **reset, "action": action, "brief": brief, "history": [user_turn], "change_days": scope,
                }  # fmt: skip
        if action == "answer":
            info.detail = "A question about your trip" if state.get("plan") else "A question"
            return {**reset, "action": "answer", "history": [user_turn]}
        info.detail = "Need one more detail"
        reply = {"role": "assistant", "text": result.reply or ASK_WHERE}
        return {**reset, "action": "clarify", "history": [user_turn, reply]}


async def locate(state: TripState, runtime: Runtime[Context]) -> dict:
    brief, web = state["brief"], runtime.context.web
    async with step(runtime, "locate", "Finding your stops on the map") as info:
        wanted = [(s["city"], s["country_code"]) for s in brief["stops"]]
        if brief["origin_city"]:
            wanted.append((brief["origin_city"], brief["origin_country_code"]))
        found = await asyncio.gather(*(find_city(web, *w) for w in wanted))
        cities = found[: len(brief["stops"])]
        if None in cities:
            unknown = brief["stops"][cities.index(None)]["city"]
            info.detail = f"Couldn't find {unknown}"
            text = f"I couldn't find “{unknown}” on the map. Which city or town did you mean?"
            return {"action": "clarify", "history": [{"role": "assistant", "text": text}]}
        start, stops = date.fromisoformat(brief["start_date"]), []
        for number, (city, asked) in enumerate(zip(cities, brief["stops"], strict=True), 1):
            stops.append(
                {**city, "stop": number, "days": asked["days"], "start_date": start.isoformat()}
            )
            start += timedelta(days=asked["days"])
        info.detail = ", ".join(f"{s['city']}, {s['country']}" for s in stops)
        origin = found[-1] if brief["origin_city"] else None
        return {"stops": stops, "origin": origin}
