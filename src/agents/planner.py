"""Draft the itinerary, check it with plain code, and send it back once if it fails."""

import json
import logging
import re
from collections import Counter
from datetime import date, timedelta
from math import ceil

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.runtime import Runtime

from src.agents.prompts import PLANNER
from src.agents.state import Context, Step, TripState, report_usage, step
from src.core.llm import structured
from src.domain.models import DraftPart, DraftPlan, PlanEdit
from src.services.geo import km_between
from src.services.stays import booking_link

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 2
LONG_HOP_KM = 30
PART_DAYS = 5
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


# ---------------------------------------------------------------- drafting


def split_days(stops: list[dict], most: int = PART_DAYS) -> list[list[dict]]:
    """
    Cut a trip into parts of at most `most` days, breaking between cities where possible.

    Each entry says which numbered days are spent at which stop.
    """
    pieces, day = [], 1
    for stop in stops:
        left = stop["days"]
        count = ceil(left / most)
        for n in range(count):
            size = left // (count - n)
            pieces.append({"stop": stop["stop"], "first": day, "last": day + size - 1})
            day, left = day + size, left - size
    parts: list[list[dict]] = []
    for piece in pieces:
        size = piece["last"] - piece["first"] + 1
        if parts and parts[-1][-1]["last"] - parts[-1][0]["first"] + 1 + size <= most:
            parts[-1].append(piece)
        else:
            parts.append([piece])
    return parts


def deal_places(places: list[dict], parts: list[list[dict]]) -> list[list[dict]]:
    """Give each part its own places, so parts written at the same time can't pick the same one."""
    dealt: list[list[dict]] = [[] for _ in parts]
    turns: Counter = Counter()
    for place in places:
        takers = [n for n, part in enumerate(parts) if place["stop"] in {p["stop"] for p in part}]
        if takers:
            turn = (place["stop"], place["kind"])
            dealt[takers[turns[turn] % len(takers)]].append(place)
            turns[turn] += 1
    return dealt


def schedule_text(state: TripState, part: list[dict]) -> str:
    """Spell out which day is where. Left to infer it, models drift by a day."""
    lines = []
    for piece in part:
        city = state["stops"][piece["stop"] - 1]["city"]
        first, last = piece["first"], piece["last"]
        lines.append(f"Day {first}" + (f" to {last}" if last > first else "") + f": {city} (stop {piece['stop']})")
        if piece["stop"] > 1 and first == 1 + sum(s["days"] for s in state["stops"][: piece["stop"] - 1]):
            before = state["stops"][piece["stop"] - 2]["city"]
            lines.append(f"  Day {first} begins with the journey from {before} to {city}.")
    return "\n".join(lines)


def research_text(state: TripState, part: list[dict], places: list[dict], about: int = 110) -> str:
    """Research as compact lines: about a third of the tokens the same JSON would take."""
    lines = []
    forecast = {d["date"]: d for w in state.get("weather") or [] for d in w["days"]}
    start = date.fromisoformat(state["brief"]["start_date"])
    for piece in part:
        n = piece["stop"]
        stop = state["stops"][n - 1]
        lines.append(f"\n## Stop {n}: {stop['city']}, {stop['country']}")
        for number in range(piece["first"], piece["last"] + 1):
            if w := forecast.get((start + timedelta(days=number - 1)).isoformat()):
                lines.append(f"Day {number} weather: low {w['lo']}C, high {w['hi']}C, rain {w['rain_mm']}mm")
        for p in places:
            if p["stop"] != n:
                continue
            if p["kind"] == "web":
                lines.append(f"web: {p['title']}: {p['text'][:250]}")
            else:
                price = f" | {p['price']}" if p["price"] else ""
                lines.append(
                    f"{p['id']} {p['kind']} | {p['name']} | {p['about'][:about]} | "
                    f"{p['lat']:.3f},{p['lon']:.3f}{price}"
                )
        for h in state.get("stays") or []:
            if h["stop"] == n:
                stars = f"{h['stars']} star " if h["stars"] else ""
                lines.append(f"{h['id']} stay | {h['name']} | {stars}{h['type']} | {h['km_to_centre']} km to centre")
    flight = state.get("flights")
    if flight and flight["mode"] == "air":
        lines.append(f"\nFlight: {flight['from']['iata']} to {flight['to']['iata']}, about {flight['hours']} h")
    return "\n".join(lines)


def _draft_text(draft: dict) -> str:
    lines = [f"Title: {draft['title']}", "Stays: " + ", ".join(p["stay_id"] for p in draft["stays"])]
    lines += [
        f"Stop {c['stop']} costs: room {c['room_per_night']}, food {c['food_per_person_day']}, "
        f"transit {c['transit_per_person_day']}"
        for c in draft["costs"]
    ]
    for day in draft["days"]:
        lines.append(f"Day {day['day']} (stop {day['stop']}): {day['theme']}")
        lines += [
            f"  {i['time']} {i['duration_min']}min {i['kind']} {i['place_id'] or '-'} {i['title']} "
            f"({i['cost_per_person']:g})"
            for i in day["items"]
        ]
    return "\n".join(lines)


def _shape(state: TripState) -> list:
    return [[s["city"], s["days"]] for s in state["stops"]]


def apply_edit(draft: dict, edit: dict, scope: list[int]) -> dict:
    """
    Swap in the changed days. Everything the edit leaves out stays exactly as it was.

    `scope` lists the days the traveller asked about. Models like to "improve" the others too,
    so anything outside it is dropped. An empty scope allows every change.
    """
    changed = {day["day"]: day for day in edit["days"] if not scope or day["day"] in scope}
    return {
        **draft,
        "reply": edit["reply"],
        "days": [changed.get(day["day"], day) for day in draft["days"]],
        "stays": draft["stays"] if scope else edit["stays"] or draft["stays"],
        "costs": draft["costs"] if scope else edit["costs"] or draft["costs"],
    }


async def planner(state: TripState, runtime: Runtime[Context]) -> dict:
    """Edit the existing draft when possible, otherwise write the next stretch of a new one."""
    brief, draft, done = state["brief"], state.get("draft"), state.get("parts") or []
    attempt = state.get("attempt", 0) + (0 if done else 1)
    redo = attempt > 1
    # Rewriting everything costs far more tokens than it needs to, and risks changing good days.
    if (
        (redo or state["action"] == "revise")
        and draft is not None
        and draft["shape"] == _shape(state)
        and len(draft["days"]) == brief["days"]
    ):
        label = "Fixing what the review found" if redo else "Updating your plan"
        async with step(runtime, f"planner{attempt}", label) as info:
            edited, info.detail = await _edit(state, runtime, redo, info)
            if redo:  # the traveller asked for the trip, not for the review's corrections
                edited["reply"] = draft["reply"]
            return {"draft": edited, "attempt": attempt, "writing": False}

    parts = split_days(state["stops"])
    first, last = parts[len(done)][0]["first"], parts[len(done)][-1]["last"]
    label = "Rewriting" if redo else "Writing"
    label += " your day-by-day plan" if len(parts) == 1 else f" days {first} to {last}"
    async with step(runtime, f"planner{attempt}-{len(done)}", label) as info:
        done = [*done, await _write(state, runtime, redo, parts, len(done), info)]
        info.detail = f"{sum(len(d['items']) for d in done[-1]['days'])} activities"
    if len(done) < len(parts):
        return {"parts": done, "attempt": attempt, "writing": True}
    whole = {**join_parts(done), "shape": _shape(state)}
    return {"draft": whole, "parts": [], "attempt": attempt, "writing": False}


def join_parts(parts: list[dict]) -> dict:
    days = [day for part in parts for day in part["days"]]
    stays = {p["stay_id"]: p for part in reversed(parts) for p in part["stays"]}
    costs = {c["stop"]: c for part in reversed(parts) for c in part["costs"]}
    return {
        **parts[0],
        "days": [{**day, "day": n} for n, day in enumerate(days, 1)],
        "stays": list(stays.values()),
        "costs": [costs[k] for k in sorted(costs)],
    }


def _brief_text(state: TripState) -> str:
    wanted = {k: v for k, v in state["brief"].items() if k not in ("stops", "assumptions") and v}
    return f"Brief: {json.dumps(wanted)}"


async def _ask(state, runtime, schema, parts: list[str], max_tokens: int, info: Step,
               complete=lambda _: True) -> dict:  # fmt: skip
    result, usage = await structured(
        schema,
        [
            SystemMessage(PLANNER.format(currency=state["brief"]["currency"])),
            HumanMessage("\n\n".join(p for p in parts if p)),
        ],
        tier="planner",
        api_key=runtime.context.groq_api_key,
        max_tokens=max_tokens,
        on_wait=info.note,
        complete=complete,
    )
    report_usage(runtime, usage)
    return result.model_dump()


def _problems(state: TripState, redo: bool) -> str:
    return "Fix these problems:\n- " + "\n- ".join(state["issues"]) if redo else ""


async def _edit(
    state: TripState, runtime: Runtime[Context], redo: bool, info: Step
) -> tuple[dict, str]:
    scope = state.get("change_days") or []
    draft, whole = state["draft"], [p for part in split_days(state["stops"], 99) for p in part]
    # Places already in the plan are listed there, so only the unused ones need describing.
    used = {i["place_id"] for d in draft["days"] for i in d["items"]}
    spare = [p for p in state.get("places") or [] if p["kind"] != "web" and p["id"] not in used]
    edit = await _ask(
        state, runtime, PlanEdit,
        [
            _brief_text(state),
            f"Schedule:\n{schedule_text(state, whole)}",
            f"<research>\nPlaces not in the plan yet:{research_text(state, whole, spare, 60)}\n</research>",
            f"<current_plan>\n{_draft_text(draft)}\n</current_plan>",
            "Edit the current plan. Return only the days that change, each one complete, "
            "including the items you keep."
            + (f" Change nothing except day {', '.join(map(str, scope))}, and mention only that in your "
               "reply: other edits are discarded." if scope else ""),
            _problems(state, redo),
            f"The traveller's words: {state['message']}",
        ],
        3500, info,
        lambda edit: all(day.items for day in edit.days),
    )  # fmt: skip
    merged = apply_edit(draft, edit, scope)
    changed = [str(new["day"]) for old, new in zip(draft["days"], merged["days"], strict=True) if new != old]
    return merged, f"Changed day {', '.join(changed)}" if changed else "Updated costs"


async def _write(
    state: TripState, runtime: Runtime[Context], redo: bool, parts: list[list[dict]], n: int, info: Step
) -> dict:  # fmt: skip
    part = parts[n]
    first, last = part[0]["first"], part[-1]["last"]
    places = deal_places(state.get("places") or [], parts)[n]
    scope = f"Write exactly {last - first + 1} days, numbered {first} to {last}."
    if len(parts) > 1:
        scope += " The other days are written separately."
        scope += " Title and overview describe the whole trip." if n == 0 else ""
    route = schedule_text(state, [p for each in parts for p in each])
    return await _ask(
        state, runtime, DraftPlan if n == 0 else DraftPart,
        [
            _brief_text(state),
            f"Whole trip:\n{route}" if len(parts) > 1 else "",
            f"Your days:\n{schedule_text(state, part)}",
            f"<research>{research_text(state, part, places)}\n</research>",
            _problems(state, redo),
            f"The traveller's words: {state['message']}",
            scope,
        ],
        2200 + (last - first + 1) * 550, info,
        lambda plan: len(plan.days) >= last - first + 1 and all(day.items for day in plan.days),
    )  # fmt: skip


# ---------------------------------------------------------------- assembling


def _minutes(value: str) -> int | None:
    match = _TIME.match(value.strip())
    return int(match[1]) * 60 + int(match[2]) if match else None


_FLIGHT = re.compile(r"\b(flight|fly)\b", re.I)
_CLAIM = re.compile(
    r"\bfree (?:entry|entrance|admission|to enter|to visit|of charge|activity)|"
    r"\b(?:entry|entrance|admission|access) (?:is )?(?:free|costs)|\bis free\b|[$€£¥]\s?\d", re.I
)  # fmt: skip


def drop_price_claims(text: str) -> str:
    """
    Remove sentences that state an entry price or free entry.

    The models learned these years ago and repeat them confidently even when
    told not to, and a wrong one costs the traveller money.
    """
    parts = re.split(r"(?<=[.;!])\s+", text)
    kept = " ".join(p for p in parts if not _CLAIM.search(p)).strip().rstrip(";")
    return kept if not kept or kept.endswith((".", "!")) else kept + "."


def _is_main_flight(state: TripState, item: dict, first_or_last_day: bool) -> bool:
    return bool(
        state.get("flights")
        and first_or_last_day
        and item["kind"] == "travel"
        and _FLIGHT.search(item["title"])
    )


def budget_for(state: TripState, draft: dict) -> dict:
    """Add the total up in code. Models are good at guessing prices and bad at sums."""
    brief, stops = state["brief"], state["stops"]
    people, rooms = brief["travelers"], ceil(brief["travelers"] / 2)
    costs = {c["stop"]: c for c in draft["costs"]}
    lodging = food = transit = 0.0
    nights_total = 0
    for stop in stops:
        cost = costs.get(stop["stop"])
        nights = stop["days"] - (1 if stop is stops[-1] else 0)
        nights_total += nights
        if cost:
            lodging += max(cost["room_per_night"], 0) * nights * rooms
            food += max(cost["food_per_person_day"], 0) * stop["days"] * people
            transit += max(cost["transit_per_person_day"], 0) * stop["days"] * people
    # Meals are already in the daily food figure, and journeys count as transport.
    activities = journeys = 0.0
    flight = state.get("flights") or {}
    for number, day in enumerate(draft["days"], 1):
        for item in day["items"]:
            cost = max(item["cost_per_person"], 0) * people
            if item["kind"] == "travel":
                # The flight there and back has its own line.
                if not _is_main_flight(state, item, number in (1, len(draft["days"]))):
                    journeys += cost
            elif item["kind"] != "eat":
                activities += cost
    fare = (flight["fare_low"] + flight["fare_high"]) / 2 if flight.get("fare_low") else 0
    plural = "s" if people > 1 else ""
    lines = [
        ("flights", "Flights", fare * people, f"Distance-based estimate, {people} return ticket{plural}"),
        ("stays", "Stays", lodging, f"{nights_total} nights, {rooms} room{'s' if rooms > 1 else ''}"),
        ("food", "Food", food, f"{brief['days']} days for {people}"),
        ("activities", "Activities", activities, "Entry fees and tours in the plan"),
        ("transport", "Getting around", transit + journeys, "Local transit, transfers and travel between stops"),
    ]
    total = round(sum(line[2] for line in lines))
    return {
        "currency": brief["currency"],
        "total": total,
        "per_person": round(total / people),
        "limit": brief["budget_total"],
        "lines": [
            {"key": key, "label": label, "amount": round(amount), "basis": basis}
            for key, label, amount, basis in lines
            if amount > 0
        ],
    }


def assemble(state: TripState) -> dict:
    """Join the draft with the research into the self-contained document the browser shows."""
    draft, brief, stops = state["draft"], state["brief"], state["stops"]
    places = {p["id"]: p for p in state.get("places") or [] if p["kind"] != "web"}
    hotels = {h["id"]: h for h in state.get("stays") or []}
    # Checking in or dropping bags happens at a hotel, so those ids are places too.
    for h in hotels.values():
        about = f"{h['stars']}-star {h['type']}" if h["stars"] else h["type"]
        places[h["id"]] = {**h, "kind": "stay", "about": about, "photo": None, "price": None}
    start = date.fromisoformat(brief["start_date"])
    forecast = {d["date"]: d for w in state.get("weather") or [] for d in w["days"]}
    # The brief decides which stop a day belongs to, not the model.
    stop_of_day = [s["stop"] for s in stops for _ in range(s["days"])]

    days = []
    for index, day in enumerate(draft["days"][: brief["days"]]):
        when = (start + timedelta(days=index)).isoformat()
        items = sorted(day["items"], key=lambda i: _minutes(i["time"]) or 0)
        days.append(
            {
                "day": index + 1,
                "date": when,
                "stop": stop_of_day[index],
                "theme": day["theme"],
                "weather": forecast.get(when),
                "items": [
                    {
                        "id": f"d{index + 1}i{n}",
                        "time": item["time"],
                        "kind": item["kind"],
                        "duration_min": max(item["duration_min"], 0),
                        "title": item["title"],
                        "detail": drop_price_claims(item["detail"])
                        or places.get(item["place_id"], {}).get("about", ""),
                        # The flights section has the fare; a second figure here would contradict it.
                        "cost": 0 if _is_main_flight(state, item, index in (0, brief["days"] - 1))
                        else max(round(item["cost_per_person"]), 0),
                        "place": places.get(item["place_id"]),
                    }
                    for n, item in enumerate(items, 1)
                ],
            }
        )

    stays, seen = [], set()
    picks = list(draft["stays"])
    # A stop whose picks no longer match the research gets the best-ranked ones instead.
    for stop in stops:
        ranked = [h for h in hotels.values() if h["stop"] == stop["stop"]]
        if not any(p["stay_id"] in {h["id"] for h in ranked} for p in picks):
            reason = "Close to the centre and nearest to your comfort level."
            picks += [{"stay_id": h["id"], "reason": reason} for h in ranked[:2]]
    for pick in picks:
        hotel = hotels.get(pick["stay_id"])
        if hotel and hotel["id"] not in seen:
            seen.add(hotel["id"])
            stop = stops[hotel["stop"] - 1]
            nights = stop["days"] - (1 if stop is stops[-1] else 0)
            link = booking_link(
                hotel["name"], stop["city"], date.fromisoformat(stop["start_date"]), nights,
                brief["travelers"],
            )  # fmt: skip
            stays.append({**hotel, "reason": pick["reason"], "booking_url": link})

    return {
        "title": draft["title"],
        "overview": draft["overview"],
        "brief": brief,
        "stops": stops,
        "origin": state.get("origin"),
        "days": days,
        "stays": stays,
        "flights": state.get("flights"),
        "weather": state.get("weather") or [],
        "budget": budget_for(state, draft),
        "packing": draft["packing"][:10],
        "tips": [t for t in map(drop_price_claims, draft["tips"]) if t][:6],
        "links": [
            {"title": p["title"], "url": p["url"]}
            for p in state.get("places") or []
            if p["kind"] == "web" and p["url"].startswith(("http://", "https://"))
        ],
        "gaps": sorted(k for k, v in state.get("gaps", {}).items() if v),
    }


# ---------------------------------------------------------------- reviewing


def review_plan(plan: dict, draft: dict, known_ids: set[str]) -> list[dict]:
    """Checks with a definite right answer. `issue` is the instruction sent back to the planner."""
    checks = []

    def check(name: str, issue: str | None, passed: str) -> None:
        checks.append({"name": name, "ok": not issue, "detail": issue or passed})

    want = plan["brief"]["days"]
    empty = [d["day"] for d in plan["days"] if not d["items"]]
    short = f"Produce exactly {want} days; there are {len(draft['days'])}." if len(draft["days"]) != want else None
    check("Every day is planned", short or (f"Days {empty} have no activities." if empty else None),
          f"{want} of {want} days")  # fmt: skip

    items = [(d, i) for d in draft["days"] for i in d["items"]]
    invented = sorted({i["place_id"] for _, i in items if i["place_id"] and i["place_id"] not in known_ids})
    grounded = sum(1 for d in plan["days"] for i in d["items"] if i["place"])
    # With no research there is nothing to ground against, and a retry cannot help.
    outings = sum(1 for _, i in items if i["kind"] in ("see", "do"))
    thin = bool(known_ids) and grounded < outings * 0.6
    check(
        "Places are real",
        f"These place ids don't exist: {', '.join(invented[:8])}." if invented
        else "Too few activities use a place_id from the research." if thin else None,
        f"{grounded} activities matched to mapped places",
    )  # fmt: skip

    visits = Counter(
        (i["place"]["id"], i["place"]["name"])
        for d in plan["days"]
        for i in d["items"]
        if i["place"] and i["place"].get("kind") != "stay"
    )
    repeats = [name for (_, name), n in visits.items() if n > 1]
    check("No repeats", f"Visited more than once: {', '.join(repeats[:5])}." if repeats else None,
          "Each place appears once")  # fmt: skip

    clashes, hops, strays = [], [], []
    for d in plan["days"]:
        previous_end, previous_place = -1, None
        for i in d["items"]:
            begins = _minutes(i["time"])
            if begins is None:
                clashes.append(f"day {d['day']} has an invalid time '{i['time'][:10]}'")
                continue
            if begins < previous_end:
                clashes.append(f"day {d['day']} {i['time']} starts before the previous item ends")
            previous_end = begins + i["duration_min"]
            place = i["place"]
            if not place:
                continue
            if place["stop"] != d["stop"]:
                strays.append(f"{place['name']} on day {d['day']} is not in that day's stop")
            elif previous_place and (km := km_between(previous_place, place)) > LONG_HOP_KM:
                hops.append(f"day {d['day']}: {previous_place['name']} to {place['name']} is {km:.0f} km")
            previous_place = place
    check("Times don't clash", "; ".join(clashes[:5]) or None, "No overlapping activities")
    check("Days are walkable or short hops", "; ".join((strays + hops)[:5]) or None,
          "No long detours within a day")  # fmt: skip

    if len(plan["stops"]) > 1:
        unreached = []
        for before, after in zip(plan["days"], plan["days"][1:], strict=False):
            moved = before["stop"] != after["stop"]
            if moved and not any(i["kind"] == "travel" for i in after["items"] + before["items"][-1:]):
                unreached.append(str(after["day"]))
        check(
            "Travel between stops",
            f"Day {', '.join(unreached)} is in a new city; begin it with the journey there "
            "(kind travel)." if unreached else None,
            "Every change of city includes the journey",
        )  # fmt: skip

    budget = plan["budget"]
    if budget["limit"]:
        over = budget["total"] - budget["limit"]
        check(
            "Within budget",
            f"The estimate is {budget['total']} {budget['currency']}, {over:.0f} over the budget of "
            f"{budget['limit']:.0f}. Choose cheaper options." if over > budget["limit"] * 0.05 else None,
            f"{budget['total']} of {budget['limit']:.0f} {budget['currency']}",
        )  # fmt: skip
    return checks


async def review(state: TripState, runtime: Runtime[Context]) -> dict:
    async with step(runtime, f"review{state['attempt']}", "Reviewing the plan") as info:
        plan = assemble(state)
        known = {p["id"] for p in state.get("places") or [] if p["kind"] != "web"}
        known |= {h["id"] for h in state.get("stays") or []}
        plan["checks"] = review_plan(plan, state["draft"], known)
        issues = [c["detail"] for c in plan["checks"] if not c["ok"]]
        info.detail = (
            f"{len(issues)} thing{'s' if len(issues) > 1 else ''} to fix" if issues
            else f"All {len(plan['checks'])} checks passed"
        )  # fmt: skip
        if not issues or state["attempt"] >= MAX_ATTEMPTS:
            update = {}
            earlier = state.get("candidate")
            if earlier and len(issues) > sum(not c["ok"] for c in earlier["plan"]["checks"]):
                # The second try made things worse, so keep the first.
                plan, update = earlier["plan"], {"draft": earlier["draft"]}
                info.detail = "Kept the earlier version, which was better"
            reply = {"role": "assistant", "text": update.get("draft", state["draft"])["reply"]}
            return {**update, "issues": [], "plan": plan, "candidate": None, "history": [reply]}
        return {"issues": issues, "candidate": {"plan": plan, "draft": state["draft"]}}
