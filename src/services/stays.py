"""Hotels from OpenStreetMap, with Wikivoyage's listings as the backup."""

import logging
from datetime import date, timedelta
from urllib.parse import urlencode

from src.core.cache import DAY
from src.services.geo import km_between
from src.services.http import Web

log = logging.getLogger(__name__)

MIRRORS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
STARS_FOR = {"budget": (1, 3), "mid": (3, 4), "comfort": (4, 4), "luxury": (5, 5)}


async def _osm_hotels(web: Web, place: dict) -> list[dict]:
    around = f"(around:4000,{place['lat']},{place['lon']})"
    query = (
        "[out:json][timeout:15];"
        f"nwr{around}[tourism~'^(hotel|hostel|guest_house)$'][name][website];out center 150;"
    )
    for mirror in MIRRORS:
        try:
            data = await web.json(
                mirror, method="POST", data={"data": query}, attempts=1, timeout=18
            )
            break
        except Exception as error:
            log.warning("Hotel source %s failed: %r", mirror, error)
    else:
        return []
    hotels = []
    for element in data.get("elements", []):
        tags, where = element["tags"], element.get("center", element)
        digits = "".join(c for c in tags.get("stars", "")[:1] if c.isdigit())
        website = tags["website"]
        hotels.append(
            {
                "name": tags.get("name:en") or tags["name"],
                "type": tags["tourism"].replace("_", " "),
                "stars": int(digits) if digits else None,
                "lat": where["lat"],
                "lon": where["lon"],
                "url": website if website.startswith(("http://", "https://")) else None,
                "source": "OpenStreetMap",
            }
        )
    return hotels


async def stays_for(web: Web, place: dict, comfort: str, places: list[dict] | None) -> list[dict]:
    async def load():
        hotels = await _osm_hotels(web, place)
        if not hotels:
            raise LookupError("no hotel data")  # raising keeps the empty result out of the cache
        return hotels

    try:
        hotels = await web.cache.remember("stays", [place["lat"], place["lon"]], 7 * DAY, load)
    except LookupError:
        hotels = [
            {
                "name": p["name"], "type": "hotel", "stars": None, "lat": p["lat"],
                "lon": p["lon"], "url": p["url"], "source": p["source"],
            }
            for p in places or []
            if p["kind"] == "sleep"
        ]  # fmt: skip
    low, high = STARS_FOR[comfort]

    def rank(hotel: dict) -> float:
        stars = hotel["stars"]
        if stars is None:
            # Unrated hostels and guest houses suit a budget trip, not a luxury one.
            gap = 0.5 if comfort == "budget" else 1.5
        else:
            gap = max(low - stars, stars - high, 0)
        return gap * 3 + km_between(place, hotel)

    return [
        {**h, "km_to_centre": round(km_between(place, h), 1)} for h in sorted(hotels, key=rank)[:8]
    ]


def booking_link(name: str, city: str, start: date, nights: int, travelers: int) -> str:
    return "https://www.booking.com/searchresults.html?" + urlencode(
        {
            "ss": f"{name}, {city}",
            "checkin": start.isoformat(),
            "checkout": (start + timedelta(days=max(nights, 1))).isoformat(),
            "group_adults": travelers,
        }
    )
