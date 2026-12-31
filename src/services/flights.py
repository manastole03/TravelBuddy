"""
Airports, distance, duration and a fare range for the route.

No free source has live fares, so the range is a distance-based estimate and
is always labelled as one. The link goes to real prices.
"""

import json
import logging
from datetime import date, timedelta
from functools import lru_cache
from math import log2
from pathlib import Path
from urllib.parse import urlencode

from src.core.cache import DAY
from src.services.geo import km_between
from src.services.http import Web

log = logging.getLogger(__name__)
AIRPORTS = Path(__file__).resolve().parent.parent / "data" / "airports.json"
GROUND_TRAVEL_KM = 250


@lru_cache(maxsize=1)
def airports() -> list[dict]:
    keys = ("iata", "name", "city", "country_code", "lat", "lon", "routes")
    return [dict(zip(keys, row, strict=True)) for row in json.loads(AIRPORTS.read_text())]


def nearest_airport(place: dict) -> dict:
    # A well-connected hub a little further out beats a small field next door: JFK over LaGuardia,
    # Fiumicino over Ciampino. `routes` is how many destinations each airport serves.
    best = min(airports(), key=lambda a: km_between(place, a) - 25 * log2(1 + a["routes"]))
    return {k: best[k] for k in ("iata", "name", "city", "lat", "lon")}


def fare_range_usd(km: float) -> tuple[int, int]:
    """Round-trip economy, per person."""
    middle = 80 + 0.11 * km
    return round(middle * 0.7, -1), round(middle * 1.4, -1)


async def usd_rate(web: Web, currency: str) -> float | None:
    if currency == "USD":
        return 1.0

    async def load():
        data = await web.json("https://api.frankfurter.dev/v1/latest", params={"base": "USD"})
        return data["rates"]

    return (await web.cache.remember("fx", ["USD"], DAY // 2, load)).get(currency)


async def _airlines(web: Web, api_key: str, dep: str, arr: str) -> list[str]:
    async def load():
        data = await web.json(
            "https://api.aviationstack.com/v1/flights",
            params={"access_key": api_key, "dep_iata": dep, "arr_iata": arr, "limit": 50},
        )
        names = {(f.get("airline") or {}).get("name") for f in data.get("data", [])}
        return sorted(n for n in names if n)[:6]

    try:
        return await web.cache.remember("airlines", [dep, arr], 7 * DAY, load)
    except Exception as error:
        # type() only: the message contains the request URL, which holds the key.
        log.warning("Airline lookup failed: %s", type(error).__name__)
        return []


async def flights_for(
    web: Web, origin: dict, first: dict, last: dict, start: date, days: int,
    currency: str, aviation_key: str | None,
) -> dict:  # fmt: skip
    km = km_between(origin, first)
    if km < GROUND_TRAVEL_KM:
        return {"mode": "ground", "km": round(km), "from": origin["city"], "to": first["city"]}
    dep, arr, back = nearest_airport(origin), nearest_airport(first), nearest_airport(last)
    air_km = km_between(dep, arr)
    end = start + timedelta(days=days - 1)
    low, high = fare_range_usd(air_km)
    rate = await usd_rate(web, currency)
    question = (
        f"Flights from {dep['iata']} to {arr['iata']} on {start.isoformat()} "
        f"returning {end.isoformat()}"
    )
    return {
        "mode": "air",
        "from": dep,
        "to": arr,
        "return_from": back,
        "km": round(air_km),
        # Cruise time plus taxi and climb; very long routes nearly always connect.
        "hours": round(air_km / 850 + 0.6 + (3 if air_km > 9000 else 0), 1),
        "likely_connection": air_km > 9000,
        "fare_low": round(low * rate) if rate else None,
        "fare_high": round(high * rate) if rate else None,
        "airlines": await _airlines(web, aviation_key, dep["iata"], arr["iata"])
        if aviation_key
        else [],
        "search_url": "https://www.google.com/travel/flights?" + urlencode({"q": question}),
    }
