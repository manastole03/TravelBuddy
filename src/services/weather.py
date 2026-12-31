"""Real forecast when the trip is close, otherwise what those dates are usually like."""

import asyncio
from datetime import date, timedelta
from statistics import mean

from src.core.cache import DAY, HOUR
from src.services.http import Web

FORECAST_HORIZON_DAYS = 15
DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum"


def _shift_year(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


async def _daily(web: Web, url: str, place: dict, start: date, end: date) -> list[dict]:
    data = await web.json(
        url,
        params={
            "latitude": place["lat"],
            "longitude": place["lon"],
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "daily": DAILY,
            "timezone": "auto",
        },
    )
    daily = data["daily"]
    return [
        {"hi": hi, "lo": lo, "rain_mm": rain or 0}
        for hi, lo, rain in zip(
            daily["temperature_2m_max"],
            daily["temperature_2m_min"],
            daily["precipitation_sum"],
            strict=True,
        )
        if hi is not None and lo is not None
    ]


async def weather_for(web: Web, place: dict, start: date, days: int, today: date) -> dict:
    end = start + timedelta(days=days - 1)
    is_forecast = start >= today and end <= today + timedelta(days=FORECAST_HORIZON_DAYS)

    async def load():
        if is_forecast:
            rows = await _daily(
                web, "https://api.open-meteo.com/v1/forecast", place, start, end
            )
            chance = None
        else:
            # Start from last year, or the year before if those dates are not in the archive yet.
            first = 1
            while _shift_year(end, first) > today - timedelta(days=7):
                first += 1
            years = await asyncio.gather(
                *(
                    _daily(
                        web,
                        "https://archive-api.open-meteo.com/v1/archive",
                        place,
                        _shift_year(start, y),
                        _shift_year(start, y) + timedelta(days=days - 1),
                    )
                    for y in range(first, first + 3)
                )
            )
            rows = [
                {k: mean(day[k] for day in same_day) for k in ("hi", "lo", "rain_mm")}
                for same_day in zip(*years, strict=False)
            ]
            wet = [day["rain_mm"] >= 1 for year in years for day in year]
            chance = round(100 * sum(wet) / len(wet)) if wet else None
        return {
            "kind": "forecast" if is_forecast else "typical",
            "wet_day_percent": chance,
            "days": [
                {
                    "date": (start + timedelta(days=i)).isoformat(),
                    "hi": round(row["hi"]),
                    "lo": round(row["lo"]),
                    "rain_mm": round(row["rain_mm"], 1),
                }
                for i, row in enumerate(rows)
            ],
        }

    ttl = 3 * HOUR if is_forecast else 7 * DAY
    args = [place["lat"], place["lon"], start.isoformat(), days, is_forecast]
    return await web.cache.remember("weather", args, ttl, load)
