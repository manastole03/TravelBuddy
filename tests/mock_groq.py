"""
A stand-in for Groq's API, for tests and for working on the UI without a key.

It rejects schemas that Groq's strict mode would reject, and its "plans" use
the real place ids found in the prompt. Run it by hand with:

    uv run uvicorn tests.mock_groq:app --port 8099
    GROQ_BASE_URL=http://127.0.0.1:8099 GROQ_API_KEY=test-key uv run python app.py
"""

import json
import re
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
CITIES = {"rome": "IT", "florence": "IT", "lisbon": "PT", "kyoto": "JP", "paris": "FR"}
# Tests set these to inject failures: {"DraftPlan": [429, ...]}. SHORT leaves days out.
SHORT, DAILY = 0, 4290  # DAILY is a 429 that only clears hours later
failures: dict[str, list[int]] = {}
calls: list[dict] = []


def strict_problems(schema: dict, path: str = "$") -> list[str]:
    problems = []
    if schema.get("type") == "object" or "properties" in schema:
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path}: additionalProperties must be false")
        if set(schema.get("required", [])) != set(properties):
            problems.append(f"{path}: every property must be required")
    for key, value in schema.items():
        children = value.values() if key in ("properties", "$defs") else (
            value if key == "anyOf" else [value] if key == "items" else []
        )  # fmt: skip
        for child in children:
            problems += strict_problems(child, f"{path}.{key}")
    return problems


def make_intake(prompt: str) -> dict:
    message = prompt.rsplit("New message:\n", 1)[-1]
    current = re.search(r"Current brief: (\{.*\})\n", prompt)
    words = message.lower()
    if message.strip().endswith("?"):
        return {"action": "answer", "reply": None, "brief": None, "change_days": []}
    cities = [c for c in CITIES if c in words]
    if current and not cities:
        brief = {k: v for k, v in json.loads(current[1]).items() if k != "days"}
        return {"action": "revise", "reply": None, "brief": brief, "change_days": [1] if "day 1" in words else []}
    if "atlantis" in words:
        cities = ["atlantisville"]
    if not cities:
        return {"action": "clarify", "reply": "Which country appeals to you?", "brief": None, "change_days": []}
    days = int((re.search(r"(\d+)[ -]day", words) or [0, 4])[1])
    share = max(days // len(cities), 1)
    budget = re.search(r"budget (\d+)", words)
    return {
        "action": "plan",
        "reply": None,
        "change_days": [],
        "brief": {
            "stops": [
                {"city": c.title(), "country_code": CITIES.get(c, "XX"), "days": share} for c in cities
            ],
            "origin_city": "New York" if "from new york" in words else None,
            "origin_country_code": "US" if "from new york" in words else None,
            "start_date": None, "travelers": 2 if "two" in words else 1,
            "budget_total": float(budget[1]) if budget else None, "currency": "USD",
            "comfort": "mid", "pace": "balanced", "interests": ["history", "food"],
            "constraints": [], "assumptions": ["Assumed a mid-range comfort level."],
        },
    }  # fmt: skip


def make_plan(prompt: str) -> dict:
    if "Edit the current plan" in prompt:
        return edit_plan(prompt)
    own = prompt.split("Your days:\n")[1].split("<research>")[0]
    pieces = [(int(s), int(a), int(b or a)) for a, b, s in re.findall(r"Day (\d+)(?: to (\d+))?: .*\(stop (\d+)\)", own)]
    stops = [p[0] for p in pieces]
    days = []
    for n, (stop, first, last) in enumerate(pieces, 1):
        section = re.split(r"\n## Stop ", prompt)[n]
        rows = re.findall(r"^(p\d{5}) (see|eat|do) \| (.*?) \| (.*?) \|", section, re.M)
        see = [r for r in rows if r[1] != "eat"]
        eat = [r for r in rows if r[1] == "eat"]
        for number in range(first, last + 1):
            chosen = [see.pop(0) for _ in range(min(3, len(see)))]
            meal = [eat.pop(0)] if eat else []
            order = chosen[:2] + meal + chosen[2:]
            travel = [{"time": "07:00", "duration_min": 90, "title": "Travel to the next stop", "kind": "travel",
                       "place_id": None, "detail": "Take the train.", "cost_per_person": 0}]  # fmt: skip
            days.append(
                {
                    "day": number, "stop": stop, "theme": f"Day {number} highlights",
                    "items": (travel if number == first else []) + [
                        {"time": t, "duration_min": 90, "title": r[2], "kind": r[1], "place_id": r[0],
                         "detail": r[3], "cost_per_person": 12}
                        for t, r in zip(("09:00", "11:00", "13:00", "15:30"), order, strict=False)
                    ],
                }
            )  # fmt: skip
    picks = re.findall(r"^(h\d{5}) stay", prompt, re.M)[:2]
    return {
        "title": "A mock trip", "overview": "Placeholder text from the mock model.",
        "reply": "Your plan is ready.",
        "days": days, "stays": [{"stay_id": i, "reason": "Close to the centre."} for i in picks],
        "costs": [{"stop": s, "room_per_night": 140, "food_per_person_day": 45,
                   "transit_per_person_day": 8} for s in stops],
        "packing": ["Comfortable shoes", "Light rain jacket"],
        "tips": ["Book major sights ahead."],
    }  # fmt: skip


def edit_plan(prompt: str) -> dict:
    """Change only day 1, using a place the plan doesn't have yet."""
    plan = prompt.split("<current_plan>")[1]
    used = set(re.findall(r"\bp\d{5}\b", plan))
    stop_one = prompt.split("## Stop 2")[0]
    rows = re.findall(r"^(p\d{5}) (see|do) \| (.*?) \|", stop_one, re.M)
    fresh = next(r for r in rows if r[0] not in used)
    item = {"time": "10:00", "duration_min": 60, "title": fresh[2], "kind": fresh[1],
            "place_id": fresh[0], "detail": "A new idea.", "cost_per_person": 5}  # fmt: skip
    day = {"day": 1, "stop": 1, "theme": "Something different", "items": [item]}
    return {"reply": "I changed day 1.", "days": [day], "stays": None, "costs": None}


def completion(message: dict, model: str) -> dict:
    return {
        "id": "mock", "object": "chat.completion", "created": int(time.time()), "model": model,
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", **message}}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
    }  # fmt: skip


def error(status: int, text: str) -> JSONResponse:
    wait = "864" if status == DAILY else "0"
    return JSONResponse({"error": {"message": text}}, 429 if status == DAILY else status, {"Retry-After": wait})


@app.get("/openai/v1/models")
async def models(request: Request):
    if "bad" in request.headers.get("authorization", ""):
        return error(401, "Invalid API Key")
    return {"data": []}


@app.post("/openai/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    calls.append(body)
    if "bad" in request.headers.get("authorization", ""):
        return error(401, "Invalid API Key")
    text = "\n".join(str(m.get("content") or "") for m in body["messages"])
    form = body.get("response_format") or {}
    if form:
        schema = form.get("json_schema", {})
        name = schema.get("name") or next(
            n for n in ("DraftPlan", "DraftPart", "PlanEdit", "Intake") if f'"title": "{n}"' in text
        )
        status = failures[name].pop(0) if failures.get(name) else None
        if status:
            return error(status, "injected failure")
        if form["type"] == "json_schema" and (problems := strict_problems(schema["schema"])):
            return error(400, "; ".join(problems))
        user = next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        made = make_intake(user) if name == "Intake" else make_plan(user)
        if status == SHORT:
            made["days"] = made["days"][:2]
        if name == "DraftPart":
            made = {k: made[k] for k in ("days", "stays", "costs")}
        return completion({"content": json.dumps(made)}, body["model"])

    if failures.get("chat"):
        return error(failures["chat"].pop(0), "injected failure")
    asked = body["messages"][-1]
    wants_tool = asked["role"] == "user" and "weather" in asked["content"].lower() and body.get("tools")

    async def chunks():
        def chunk(delta: dict, finish=None) -> str:
            data = {"id": "mock", "object": "chat.completion.chunk", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}  # fmt: skip
            return f"data: {json.dumps(data)}\n\n"

        if wants_tool:
            call = {"name": "get_weather", "arguments": '{"city": "Rome", "start_date": "2027-05-01", "days": 3}'}
            yield chunk({"role": "assistant", "tool_calls": [
                {"index": 0, "id": "call_1", "type": "function", "function": call}]})  # fmt: skip
            yield chunk({}, "tool_calls")
        else:
            for word in "Mostly **mild** days, so pack layers.".split(" "):
                yield chunk({"role": "assistant", "content": word + " "})
            yield chunk({}, "stop")
        yield "data: [DONE]\n\n"

    return StreamingResponse(chunks(), media_type="text/event-stream")
