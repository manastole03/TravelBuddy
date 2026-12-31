"""The whole app, with fake AI and fake travel data: no network, no keys, no database."""

import json
import os

# Set before the app is imported, so a developer's real .env never leaks into tests.
os.environ.update(GROQ_API_KEY="test-key", GROQ_BASE_URL="http://groq.test", LOG_LEVEL="WARNING",
                  CACHE_ENABLED="false")  # fmt: skip

import httpx
import pytest
from langchain_groq import ChatGroq

from src.core import llm, settings
from tests import mock_groq

CITIES = {
    "Rome": (41.89, 12.51, "Italy", "IT", "Europe/Rome"),
    "Florence": (43.77, 11.25, "Italy", "IT", "Europe/Rome"),
    "Lisbon": (38.72, -9.13, "Portugal", "PT", "Europe/Lisbon"),
    "New York": (40.71, -74.0, "United States", "US", "America/New_York"),
}


class FakeWorld(httpx.AsyncBaseTransport):
    """Answers for every public data source. Add a host to `down` to break it."""

    def __init__(self):
        self.down: set[str] = set()
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host, query = request.url.host, request.url.params
        if host in self.down:
            return httpx.Response(503, request=request)
        return httpx.Response(200, json=self.answer(host, query), request=request)

    def answer(self, host: str, q: httpx.QueryParams) -> dict:
        if host == "geocoding-api.open-meteo.com":
            if q["name"] not in CITIES:
                return {}
            lat, lon, country, code, zone = CITIES[q["name"]]
            return {"results": [{"name": q["name"], "latitude": lat, "longitude": lon, "country": country,
                                 "country_code": code, "timezone": zone, "population": 1_000_000}]}  # fmt: skip
        if host.endswith("open-meteo.com"):
            from datetime import date

            days = (date.fromisoformat(q["end_date"]) - date.fromisoformat(q["start_date"])).days + 1
            return {"daily": {"temperature_2m_max": [24.4] * days, "temperature_2m_min": [15.2] * days,
                              "precipitation_sum": [0.4] * days}}  # fmt: skip
        if host == "en.wikipedia.org":
            lat, lon = map(float, q["gsrsearch"].split(",")[1:])
            pages = [
                {"index": n, "title": f"Museum {n} {lat:.0f}", "description": "Museum in the old town",
                 "coordinates": [{"lat": lat + n / 1000, "lon": lon}], "fullurl": "https://example.org"}
                for n in range(30)
            ]  # fmt: skip
            pages.append({"index": 99, "title": "Opus Dei", "description": "Catholic religious order",
                          "coordinates": [{"lat": lat, "lon": lon}]})  # fmt: skip
            return {"query": {"pages": pages}}
        if host == "en.wikivoyage.org":
            if q.get("list"):
                return {"query": {"allpages": []}}
            lat, lon, *_ = CITIES[q["titles"]]
            text = "\n".join(
                f"* {{{{eat | name=Trattoria {n} | lat={lat + n / 1000} | long={lon} | content=Good [[pasta]]}}}}"
                for n in range(12)
            )
            return {"query": {"pages": [{"revisions": [{"slots": {"main": {"content": text}}}]}]}}
        if host.startswith("overpass"):
            return {"elements": []}
        if host == "api.frankfurter.dev":
            return {"rates": {"EUR": 0.9}}
        raise AssertionError(f"Unexpected request to {host}")


@pytest.fixture
def world():
    return FakeWorld()


@pytest.fixture
async def client(world, monkeypatch):
    import app as app_module

    for name in ("database_url", "redis_url", "tavily_api_key", "aviationstack_api_key"):
        monkeypatch.setattr(settings.get_settings(), name, None)
    monkeypatch.setattr(app_module, "make_client", lambda: httpx.AsyncClient(transport=world))

    # Point the real Groq client at the in-process mock.
    def model(name, api_key, max_tokens, effort, retries):
        return ChatGroq(
            model=name, api_key=api_key, base_url="http://groq.test", max_tokens=max_tokens,
            max_retries=0, reasoning_effort=effort,
            http_async_client=httpx.AsyncClient(transport=httpx.ASGITransport(mock_groq.app)),
        )  # fmt: skip

    monkeypatch.setattr(llm, "_model", model)
    waits = llm.retry_after
    monkeypatch.setattr(llm, "retry_after", lambda e: w if (w := waits(e)) > llm.LONGEST_WAIT else 0)
    mock_groq.failures.clear()
    mock_groq.calls.clear()
    app = app_module.create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            http.app = app
            yield http


@pytest.fixture
def plan_trip(client):
    async def go(message="", http=None, **body) -> dict:
        reply = await (http or client).post("/api/runs", json={"message": message, **body})
        assert reply.status_code == 200, reply.text
        events = [json.loads(x[6:]) for x in reply.text.split("\n\n") if x.startswith("data: ")]
        by_type = {e["type"]: e for e in events}
        return {
            "events": events,
            "id": by_type["started"]["trip_id"],
            "steps": {e["id"]: e for e in events if e["type"] == "step"},
            "error": by_type.get("error"),
            **by_type["trip"]["snapshot"],
        }

    return go
