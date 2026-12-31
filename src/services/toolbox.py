"""Lookups shared by the concierge agent and the MCP server."""

from datetime import date

from src.services.flights import usd_rate
from src.services.geo import find_city
from src.services.http import Web
from src.services.places import places_for, shortlist, web_search
from src.services.weather import weather_for


async def find_places(web: Web, city: str, kind: str, country_code: str | None = None) -> list | dict:
    place = await find_city(web, city, country_code)
    if not place:
        return {"error": f"No city called {city}"}
    if kind not in ("see", "eat", "do"):
        return {"error": "kind must be see, eat or do"}
    limits = {"see": 0, "eat": 0, "do": 0, kind: 12}
    found = shortlist(await places_for(web, place), place, **limits)
    return [{k: p[k] for k in ("name", "about", "price", "url", "source")} for p in found]


async def get_weather(web: Web, city: str, start_date: str, days: int, today: date) -> dict:
    place = await find_city(web, city, None)
    if not place:
        return {"error": f"No city called {city}"}
    try:
        start = max(date.fromisoformat(start_date), today)
    except ValueError:
        return {"error": "start_date must be YYYY-MM-DD"}
    result = await weather_for(web, place, start, min(max(days, 1), 14), today)
    return {"city": place["city"], "country": place["country"], **result}


async def convert_currency(web: Web, amount: float, source: str, target: str) -> dict:
    from_rate = await usd_rate(web, source.upper())
    to_rate = await usd_rate(web, target.upper())
    if not from_rate or not to_rate:
        return {"error": "Unsupported currency"}
    return {"amount": round(amount / from_rate * to_rate, 2), "currency": target.upper()}


async def search_web(web: Web, api_key: str | None, query: str) -> list | dict:
    if not api_key:
        return {"error": "Web search needs TAVILY_API_KEY"}
    return await web_search(web, api_key, query[:300])
