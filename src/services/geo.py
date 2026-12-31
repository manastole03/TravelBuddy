"""City lookup (Open-Meteo) and distance maths."""

from math import asin, cos, radians, sin, sqrt

from src.core.cache import DAY
from src.services.http import Web


def km_between(a: dict, b: dict) -> float:
    lat1, lon1, lat2, lon2 = map(radians, (a["lat"], a["lon"], b["lat"], b["lon"]))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 12742 * asin(sqrt(h))


async def find_city(web: Web, name: str, country_code: str | None) -> dict | None:
    async def load():
        data = await web.json(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": name, "count": 20, "language": "en"},
        )
        return data.get("results") or []

    results = await web.cache.remember("geo", [name.lower()], 30 * DAY, load)
    if country_code:
        same = [r for r in results if r.get("country_code", "").upper() == country_code.upper()]
        results = same or results
    if not results:
        return None
    # The biggest match wins: "Rome" is Italy, not Georgia, unless a country says otherwise.
    best = max(results, key=lambda r: r.get("population") or 0)
    return {
        "city": best["name"],
        "country": best.get("country", ""),
        "country_code": best.get("country_code", ""),
        "lat": best["latitude"],
        "lon": best["longitude"],
        "timezone": best.get("timezone") or "UTC",
    }
