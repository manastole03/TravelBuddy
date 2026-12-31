"""Logic with sharp edges: dates, budgets, parsing and the plan checks."""

import copy
from datetime import date

import pytest

from src.agents.intake import tidy_brief
from src.agents.planner import (
    apply_edit,
    budget_for,
    deal_places,
    drop_price_claims,
    review_plan,
    split_days,
)
from src.agents.research import stable_id
from src.services.flights import nearest_airport
from src.services.places import clean_wikitext, parse_listings

BRIEF = {
    "stops": [{"city": "Rome", "country_code": "IT", "days": 5}], "origin_city": None,
    "origin_country_code": None, "start_date": "2026-09-10", "travelers": 2, "budget_total": None,
    "currency": "usd", "comfort": "mid", "pace": "balanced", "interests": [], "constraints": [],
    "assumptions": ["Assumed 10 September 2026"],
}  # fmt: skip


def test_a_past_month_rolls_to_next_year():
    brief = tidy_brief(BRIEF, date(2026, 12, 31), 14)
    assert brief["start_date"] == "2027-09-10"
    assert brief["assumptions"] == ["No year given, so this starts on 10 September 2027."]
    assert brief["currency"] == "USD"


def test_long_trips_are_trimmed_and_said_so():
    stops = [{"city": c, "country_code": "IT", "days": 10} for c in ("Rome", "Florence", "Milan")]
    brief = tidy_brief({**BRIEF, "stops": stops}, date(2026, 1, 1), 14)
    assert [s["days"] for s in brief["stops"]] == [10, 4]
    assert "Trimmed to 14 days" in brief["assumptions"][-1]


def test_a_city_visited_twice_becomes_one_stop():
    stops = [{"city": c, "country_code": "IT", "days": d} for c, d in (("Rome", 2), ("Florence", 2), ("rome", 1))]
    brief = tidy_brief({**BRIEF, "stops": stops}, date(2026, 1, 1), 14)
    assert [(s["city"], s["days"]) for s in brief["stops"]] == [("Rome", 3), ("Florence", 2)]
    assert brief["days"] == 5


@pytest.mark.parametrize("start", [None, "soon", "2031-01-01"])
def test_unusable_dates_get_a_default(start):
    assert tidy_brief({**BRIEF, "start_date": start}, date(2026, 1, 1), 14)["start_date"] == "2026-02-12"


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Great dome. Free entry on weekdays.", "Great dome."),
        ("Entry is free; go early.", "go early."),
        ("Tickets are €12.", ""),
        ("Free time to wander the old town.", "Free time to wander the old town."),
    ],
)
def test_unverified_price_claims_are_dropped(text, kept):
    assert drop_price_claims(text) == kept


def test_listings_with_nested_templates():
    text = "* {{eat | name=[[Da Enzo|Enzo]] | lat=41.8 | long=12.4 | price={{EUR|15}} | content='''Good''' <ref>x</ref>pasta}} {{see|name=Skip}}"
    [listing] = parse_listings(text)
    assert listing["name"] == "Enzo"
    assert listing["price"] == "EUR 15"
    assert listing["content"] == "Good pasta"
    assert parse_listings("{{eat | name=never closed") == [{"type": "eat"}]
    assert clean_wikitext("[https://x.org Site] &yen;500") == "Site ¥500"


@pytest.mark.parametrize(
    ("lat", "lon", "iata"),
    [(41.89, 12.51, "FCO"), (51.5, -0.12, "LHR"), (33.42, -111.94, "PHX"), (48.85, 2.35, "CDG")],
)
def test_airport_choice_prefers_hubs(lat, lon, iata):
    assert nearest_airport({"lat": lat, "lon": lon})["iata"] == iata


def test_edit_leaves_other_days_alone():
    draft = {"days": [{"day": 1, "theme": "a"}, {"day": 2, "theme": "b"}], "stays": ["s"], "costs": ["c"]}
    edit = {"reply": "ok", "days": [{"day": 2, "theme": "new"}], "stays": None, "costs": None}
    merged = apply_edit(draft, edit, [])
    assert [d["theme"] for d in merged["days"]] == ["a", "new"]
    assert merged["stays"] == ["s"]


def test_edit_cannot_touch_days_nobody_asked_about():
    draft = {"days": [{"day": 1, "theme": "a"}, {"day": 2, "theme": "b"}], "stays": ["s"], "costs": ["c"]}
    everything = [{"day": 1, "theme": "x"}, {"day": 2, "theme": "y"}]
    merged = apply_edit(draft, {"reply": "ok", "days": everything, "stays": ["t"], "costs": None}, [2])
    assert [d["theme"] for d in merged["days"]] == ["a", "y"]
    assert merged["stays"] == ["s"]


def test_ids_are_stable():
    spot = {"name": "Uffizi", "lat": 43.76, "lon": 11.25}
    assert stable_id("p", spot) == stable_id("p", dict(spot))


def _plan() -> tuple[dict, dict]:
    def place(id, lat, stop=1):
        return {"id": id, "name": id, "lat": lat, "lon": 12.5, "stop": stop}

    def item(time, spot, minutes=60):
        return {"time": time, "duration_min": minutes, "kind": "see", "place": spot,
                "place_id": spot and spot["id"]}  # fmt: skip

    days = [{"day": 1, "stop": 1, "items": [item("09:00", place("a", 41.90)), item("11:00", place("b", 41.91))]}]
    plan = {
        "brief": {"days": 1}, "days": days, "stops": [{}],
        "budget": {"limit": 1000, "total": 900, "currency": "USD"},
    }  # fmt: skip
    return plan, {"days": copy.deepcopy(days)}


def _failed(plan, draft) -> set[str]:
    return {c["name"] for c in review_plan(plan, draft, {"a", "b"}) if not c["ok"]}


def test_good_plan_passes():
    assert _failed(*_plan()) == set()


def test_review_catches_each_problem():
    plan, draft = _plan()
    plan["days"][0]["items"][0]["duration_min"] = 180
    assert _failed(plan, draft) == {"Times don't clash"}

    plan, draft = _plan()
    plan["days"][0]["items"][1]["place"]["lat"] = 43.0
    assert _failed(plan, draft) == {"Days are walkable or short hops"}

    plan, draft = _plan()
    draft["days"][0]["items"][0]["place_id"] = "made-up"
    assert _failed(plan, draft) == {"Places are real"}

    plan, draft = _plan()
    plan["days"][0]["items"][1]["place"].update(id="a", name="a")
    assert _failed(plan, draft) == {"No repeats"}

    plan, draft = _plan()
    plan["budget"]["total"] = 1200
    assert _failed(plan, draft) == {"Within budget"}

    plan, draft = _plan()
    plan["brief"]["days"] = 2
    assert _failed(plan, draft) == {"Every day is planned"}


def test_long_trips_split_between_cities_first():
    def spans(*days):
        stops = [{"stop": n, "days": d} for n, d in enumerate(days, 1)]
        return [[(p["stop"], p["first"], p["last"]) for p in part] for part in split_days(stops)]

    assert spans(3, 2) == [[(1, 1, 3), (2, 4, 5)]]
    assert spans(4, 3, 3) == [[(1, 1, 4)], [(2, 5, 7)], [(3, 8, 10)]]
    assert spans(7) == [[(1, 1, 3)], [(1, 4, 7)]]


def test_parts_never_share_a_place():
    places = [{"id": n, "stop": 1, "kind": "see"} for n in range(9)]
    dealt = deal_places(places, split_days([{"stop": 1, "days": 8}]))
    assert [len(d) for d in dealt] == [5, 4]
    assert len({p["id"] for d in dealt for p in d}) == 9


def test_budget_counts_each_cost_once():
    def item(kind, cost, title=""):
        return {"kind": kind, "cost_per_person": cost, "title": title}

    state = {
        "brief": {"travelers": 2, "days": 2, "currency": "USD", "budget_total": None},
        "stops": [{"stop": 1, "days": 2}],
        "flights": {"mode": "air", "fare_low": 400, "fare_high": 600},
    }
    draft = {
        "costs": [{"stop": 1, "room_per_night": 100, "food_per_person_day": 40, "transit_per_person_day": 5}],
        "days": [
            {"items": [item("travel", 900, "Flight to Rome"), item("travel", 20, "Train to town")]},
            {"items": [item("eat", 30), item("see", 15)]},
        ],
    }
    amounts = {x["key"]: x["amount"] for x in budget_for(state, draft)["lines"]}
    assert amounts == {"flights": 1000, "stays": 100, "food": 160, "activities": 30, "transport": 60}
