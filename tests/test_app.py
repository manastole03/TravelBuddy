"""End to end through HTTP, the graph and the real Groq client."""

import httpx

from src.agents.concierge import trip_text
from tests import mock_groq

TWO_STOPS = "6 day trip to Rome and Florence from New York for two, budget 9000"


async def test_plans_a_trip_from_real_places(plan_trip):
    trip = await plan_trip(TWO_STOPS)
    plan = trip["plan"]
    assert trip["error"] is None
    assert [s["city"] for s in plan["stops"]] == ["Rome", "Florence"]
    assert [d["stop"] for d in plan["days"]] == [1, 1, 1, 2, 2, 2]
    assert all(i["place"] for d in plan["days"] for i in d["items"] if i["kind"] != "travel")
    assert plan["flights"]["to"]["iata"] == "FCO"
    assert all(c["ok"] for c in plan["checks"]), plan["checks"]
    assert "Opus Dei" not in str(plan)
    assert plan["budget"]["total"] == sum(x["amount"] for x in plan["budget"]["lines"])


async def test_long_trips_are_written_in_parts_without_repeats(plan_trip):
    trip = await plan_trip("12 day trip to Rome and Florence")
    plan = trip["plan"]
    assert [d["stop"] for d in plan["days"]] == [1] * 6 + [2] * 6
    parts = [c for c in mock_groq.calls if "DraftP" in str(c.get("response_format"))]
    assert len(parts) == 4
    assert next(c for c in plan["checks"] if c["name"] == "No repeats")["ok"]


async def test_long_trip_resumes_at_the_part_that_failed(plan_trip):
    mock_groq.failures["DraftPart"] = [429] * 3
    trip = await plan_trip("12 day trip to Rome and Florence")
    assert trip["error"]["code"] == "rate_limited" and trip["resumable"]
    mock_groq.calls.clear()
    resumed = await plan_trip(resume=True, trip_id=trip["id"])
    assert len(resumed["plan"]["days"]) == 12
    assert "DraftPlan" not in str([c.get("response_format") for c in mock_groq.calls])


async def test_revision_changes_only_what_was_asked(plan_trip, world):
    first = await plan_trip(TWO_STOPS)
    world.requests.clear()
    second = await plan_trip("Swap something on day 1", trip_id=first["id"])
    before, after = first["plan"]["days"], second["plan"]["days"]
    assert before[0] != after[0]
    assert before[1:] == after[1:]
    assert second["steps"]["weather"]["detail"].startswith("Unchanged")
    assert not [r for r in world.requests if "geocoding" not in r.url.host]
    assert [m["role"] for m in second["messages"]] == ["user", "assistant"] * 2


async def test_question_streams_an_answer_using_a_tool(plan_trip):
    trip = await plan_trip("4 days in Rome")
    answer = await plan_trip("What will the weather be like?", trip_id=trip["id"])
    assert "".join(e["text"] for e in answer["events"] if e["type"] == "token").strip()
    assert answer["steps"]["tool0-0"]["status"] == "done"
    assert answer["plan"] == trip["plan"]


async def test_asks_when_there_is_no_destination(plan_trip):
    trip = await plan_trip("I need a holiday")
    assert trip["plan"] is None
    assert trip["messages"][-1] == {"role": "assistant", "text": "Which country appeals to you?"}


async def test_unknown_city_is_questioned_not_invented(plan_trip):
    trip = await plan_trip("4 days in Atlantis")
    assert trip["plan"] is None
    assert "couldn't find" in trip["messages"][-1]["text"]


async def test_one_dead_source_does_not_sink_the_trip(plan_trip, world):
    world.down = {"archive-api.open-meteo.com", "api.open-meteo.com"}
    trip = await plan_trip("4 days in Rome")
    assert trip["plan"]["gaps"] == ["weather"]
    assert len(trip["plan"]["days"]) == 4


async def test_rate_limited_planner_falls_back_to_the_other_model(plan_trip):
    mock_groq.failures["DraftPlan"] = [429]
    trip = await plan_trip("4 days in Rome")
    assert trip["plan"]
    planning = [c["model"] for c in mock_groq.calls if "DraftPlan" in str(c.get("response_format"))]
    assert planning == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


async def test_other_model_takes_over_when_the_small_one_is_out_of_quota(plan_trip):
    mock_groq.failures.update({"Intake": [mock_groq.DAILY], "chat": [mock_groq.DAILY]})
    trip = await plan_trip("4 days in Rome")
    assert trip["plan"] and trip["error"] is None
    answer = await plan_trip("What will the weather be like?", trip_id=trip["id"])
    assert answer["error"] is None and answer["messages"][-1]["role"] == "assistant"


async def test_a_spent_daily_quota_is_explained_at_once(plan_trip):
    mock_groq.failures["Intake"] = [mock_groq.DAILY] * 2
    trip = await plan_trip("4 days in Rome")
    assert trip["error"]["code"] == "daily_limit"
    assert "your own free Groq key" in trip["error"]["message"]


async def test_waits_for_the_model_that_frees_up_first(plan_trip):
    mock_groq.failures["DraftPlan"] = [429, mock_groq.DAILY]
    assert (await plan_trip("4 days in Rome"))["plan"]
    mock_groq.failures["DraftPlan"] = [mock_groq.DAILY, 429]
    assert (await plan_trip("4 days in Rome"))["plan"]


async def test_a_plan_with_missing_days_is_never_accepted(plan_trip):
    mock_groq.failures["DraftPlan"] = [mock_groq.SHORT]
    trip = await plan_trip("4 days in Rome")
    assert len(trip["plan"]["days"]) == 4
    mock_groq.failures["DraftPlan"] = [mock_groq.SHORT] * 3
    trip = await plan_trip("4 days in Rome")
    assert trip["plan"] is None and trip["resumable"]
    assert trip["error"]["code"] == "incomplete"


async def test_failed_run_resumes_without_repeating_work(plan_trip, world):
    mock_groq.failures["DraftPlan"] = [429] * 3
    trip = await plan_trip("4 days in Rome")
    assert trip["error"]["code"] == "rate_limited"
    assert trip["resumable"] and trip["plan"] is None
    world.requests.clear()
    resumed = await plan_trip(resume=True, trip_id=trip["id"])
    assert resumed["plan"] and not resumed["resumable"]
    assert "intake" not in resumed["steps"] and not world.requests


async def test_unusable_json_falls_back_to_plain_json(plan_trip):
    mock_groq.failures["DraftPlan"] = [400]
    assert (await plan_trip("4 days in Rome"))["plan"]


async def test_trips_are_private_to_the_browser(client, plan_trip):
    trip = await plan_trip("4 days in Rome")
    assert [t["id"] for t in (await client.get("/api/trips")).json()] == [trip["id"]]
    async with httpx.AsyncClient(transport=client._transport, base_url="http://test") as stranger:
        assert (await stranger.get("/api/trips")).json() == []
        assert (await stranger.get(f"/api/trips/{trip['id']}")).status_code == 404
        assert (await stranger.delete(f"/api/trips/{trip['id']}")).status_code == 404
        body = {"message": "hi", "trip_id": trip["id"]}
        assert (await stranger.post("/api/runs", json=body)).status_code == 404


async def test_share_link_hides_the_conversation_and_can_be_revoked(client, plan_trip):
    trip = await plan_trip("4 days in Rome")
    url = f"/api/trips/{trip['id']}/share"
    token = (await client.put(url, json={"shared": True})).json()["share_token"]
    shared = await client.get(f"/api/shared/{token}")
    assert set(shared.json()) == {"title", "plan"}
    assert (await client.get(f"/api/shared/{token}/calendar.ics")).status_code == 200
    await client.put(url, json={"shared": False})
    assert (await client.get(f"/api/shared/{token}")).status_code == 404


async def test_calendar_uses_the_destination_time_zone(client, plan_trip):
    trip = await plan_trip("4 days in Lisbon")
    ics = (await client.get(f"/api/trips/{trip['id']}/calendar.ics")).text
    assert ics.count("BEGIN:VEVENT") == sum(len(d["items"]) for d in trip["plan"]["days"])
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))


async def test_delete_removes_the_trip(client, plan_trip):
    trip = await plan_trip("4 days in Rome")
    assert (await client.delete(f"/api/trips/{trip['id']}")).status_code == 204
    assert (await client.get(f"/api/trips/{trip['id']}")).status_code == 404


async def test_rejects_bad_input(client):
    assert (await client.post("/api/runs", json={"message": "  "})).status_code == 422
    assert (await client.post("/api/runs", json={"message": "x" * 3000})).status_code == 422
    assert (await client.post("/api/runs", json={"resume": True})).status_code == 422


async def test_rate_limit(client, monkeypatch):
    from src.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "runs_per_window", 2)
    codes = [(await client.post("/api/runs", json={"message": "I need a holiday"})).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


async def test_never_returns_the_key_and_sets_security_headers(client):
    reply = await client.get("/api/config")
    assert "test-key" not in reply.text
    assert "httponly" in reply.headers["set-cookie"].lower()
    assert "default-src 'self'" in reply.headers["content-security-policy"]


async def test_groq_key_is_not_written_to_checkpoints(client, plan_trip):
    await plan_trip("4 days in Rome")
    stored = str(client.app.state.checkpointer.storage) + str(client.app.state.checkpointer.blobs)
    assert "test-key" not in stored


async def test_own_key_lives_in_an_encrypted_cookie_and_skips_the_site_cap(client, plan_trip, monkeypatch):
    from src.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "site_runs_per_day", 1)
    monkeypatch.setattr(client.app.state.web, "client", httpx.AsyncClient(transport=httpx.ASGITransport(mock_groq.app)))
    monkeypatch.setattr(get_settings(), "groq_base_url", "http://groq.test")
    await plan_trip("I need a holiday")
    blocked = await client.post("/api/runs", json={"message": "I need a holiday"})
    assert blocked.status_code == 429 and "your own" in blocked.json()["detail"]
    saved = await client.put("/api/config/key", json={"groq_api_key": "visitor-key-1"})
    assert saved.json()["key_source"] == "session"
    assert "visitor-key-1" not in saved.headers["set-cookie"]
    await plan_trip("I need a holiday")
    client.cookies.set("travelbrain_key", "tampered")
    assert (await client.get("/api/config")).json()["key_source"] == "server"


async def test_only_one_run_per_trip_and_stop_ends_it(client, plan_trip):
    trip = await plan_trip("I need a holiday")
    trips = client.app.state.trips
    assert await trips.claim(trip["id"], 60)
    busy = await client.post("/api/runs", json={"message": "hi", "trip_id": trip["id"]})
    assert busy.status_code == 409
    assert (await client.delete(f"/api/trips/{trip['id']}")).status_code == 409
    assert (await client.post(f"/api/trips/{trip['id']}/stop")).status_code == 204
    assert await trips.stop_requested(trip["id"])
    await trips.release(trip["id"])
    assert (await client.get(f"/api/trips/{trip['id']}")).json()["running"] is False


def test_vercel_serves_the_same_security_policy():
    import json
    from pathlib import Path

    from app import CONTENT_SECURITY_POLICY

    config = json.loads(Path("vercel.json").read_text())
    assert config["headers"][0]["headers"][0]["value"] == CONTENT_SECURITY_POLICY


async def test_review_fixes_do_not_replace_the_reply(plan_trip, monkeypatch):
    checks = [[{"name": "No repeats", "ok": False, "detail": "Visited twice."}], []]
    monkeypatch.setattr("src.agents.planner.review_plan", lambda *_: checks.pop(0))
    trip = await plan_trip("4 days in Rome")
    assert trip["plan"]["days"][0]["theme"] == "Something different"  # the fix was applied
    assert trip["messages"][-1]["text"] == "Your plan is ready."


async def test_intake_sees_numbered_days_when_revising(plan_trip):
    trip = await plan_trip(TWO_STOPS)
    mock_groq.calls.clear()
    await plan_trip("Swap something on day 1", trip_id=trip["id"])
    assert "Day 6 (the last day): " in str(mock_groq.calls[0]["messages"])


async def test_concierge_is_told_how_cold_each_city_gets(plan_trip):
    trip = await plan_trip(TWO_STOPS)
    text = trip_text(trip["plan"])
    assert "Late evenings in Rome: about" in text and "Late evenings in Florence: about" in text
