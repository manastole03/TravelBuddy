"""
Real places to visit and eat.

Sights come from Wikipedia ranked by how many articles link to them, which
tracks fame well. Food and activities come from Wikivoyage's curated listings.
"""

import asyncio
import logging
import re

from src.core.cache import DAY
from src.services.geo import km_between
from src.services.http import Web

log = logging.getLogger(__name__)

_SIGHT = re.compile(
    r"museum|church|basilica|cathedral|temple|shrine|palace|castle|park\b|garden|square|piazza|"
    r"plaza|fountain|monument|tower|bridge|amphitheat|ruin|ancient|galler|market|beach|historic|"
    r"landmark|hill|mountain|mosque|synagogue|fort|building|street|neighbou?rhood|zoo|aquarium|"
    r"opera|theat|chapel|island|lake|waterfall|viewpoint|statue|skyscraper|pagoda|monastery|abbey|"
    r"villa|attraction|promenade|canal|mausoleum|archaeolog|heritage|observation|stadium",
    re.I,
)
_NOT_SIGHT = re.compile(
    r"universit|college|school|\bclub\b|former|demolished|company|corporation|organi[sz]ation|"
    r"\border\b|parliament|legislat|diocese|battle|railway|airport|station|hospital|newspaper|"
    r"broadcast|\bcity\b(?! (?:park|square|hall))|capital of|district of|municipality|embassy|"
    r"congregation|prelature|religious|catholic lay|society of|event|attack|frescoes|painting|sculpture by|team|\bward\b",
    re.I,
)


async def _wikipedia_sights(web: Web, place: dict) -> list[dict]:
    data = await web.json(
        "https://en.wikipedia.org/w/api.php",
        attempts=4,
        params={
            "action": "query", "format": "json", "formatversion": 2,
            "generator": "search",
            "gsrsearch": f"nearcoord:12km,{place['lat']},{place['lon']}",
            "gsrsort": "incoming_links_desc", "gsrlimit": 50,
            "prop": "pageimages|description|coordinates|info", "inprop": "url",
            "piprop": "thumbnail", "pithumbsize": 640, "pilimit": 50, "colimit": 50,
        },
    )  # fmt: skip
    found = []
    pages = data.get("query", {}).get("pages", [])
    for page in sorted(pages, key=lambda p: p.get("index", 0)):
        about = page.get("description") or ""
        where = (page.get("coordinates") or [None])[0]
        if not where or not _SIGHT.search(about) or _NOT_SIGHT.search(about):
            continue
        photo = page.get("thumbnail", {}).get("source")
        found.append(
            {
                "kind": "see",
                "name": re.sub(r"(, [^,]+| \([^)]*\))$", "", page["title"]),
                "about": about,
                "lat": where["lat"],
                "lon": where["lon"],
                "photo": photo if photo and ".svg" not in photo else None,
                "url": page.get("fullurl"),
                "price": None,
                "source": "Wikipedia",
            }
        )
    return found


def clean_wikitext(text: str) -> str:
    text = re.sub(r"<ref.*?(/>|</ref>)|<!--.*?-->|<[^>]+>", "", text, flags=re.S)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+ ?([^\]]*)\]", r"\1", text)
    text = re.sub(r"\{\{\s*(EUR|USD|GBP|JPY|INR)\s*\|([^}|]*)[^}]*\}\}", r"\1 \2", text)
    text = re.sub(r"\{\{[^{}]*\}\}|'{2,}", "", text)
    return re.sub(r"\s+", " ", text.replace("&yen;", "¥").replace("&nbsp;", " ")).strip()


def parse_listings(wikitext: str) -> list[dict]:
    """Extract {{eat|...}}-style templates, allowing for templates nested inside them."""
    listings = []
    for match in re.finditer(r"\{\{\s*(eat|do|sleep)\s*\|", wikitext, re.I):
        depth, i, fields, begin = 1, match.end(), [], match.end()
        while i < len(wikitext) and depth:
            pair = wikitext[i : i + 2]
            if pair in ("{{", "[["):
                depth, i = depth + 1, i + 2
            elif pair in ("}}", "]]"):
                depth, i = depth - 1, i + 2
                if not depth:
                    fields.append(wikitext[begin : i - 2])
            else:
                if wikitext[i] == "|" and depth == 1:
                    fields.append(wikitext[begin:i])
                    begin = i + 1
                i += 1
        pairs = (field.split("=", 1) for field in fields if "=" in field)
        values = {k.strip(): clean_wikitext(v) for k, v in pairs}
        listings.append({"type": match[1].lower(), **values})
    return listings


async def _wikivoyage(web: Web, place: dict) -> list[dict]:
    api = "https://en.wikivoyage.org/w/api.php"
    base = {"action": "query", "format": "json", "formatversion": 2}
    city = place["city"]
    pages = await web.json(
        api, attempts=4, params={**base, "list": "allpages", "apprefix": f"{city}/", "aplimit": 40}
    )
    titles = [city] + [p["title"] for p in pages["query"]["allpages"]]
    data = await web.json(
        api,
        attempts=4,
        params={
            **base, "prop": "revisions", "rvprop": "content", "rvslots": "main",
            "redirects": 1, "titles": "|".join(titles[:40]),
        },
    )  # fmt: skip
    found = []
    for page in data["query"]["pages"]:
        if "revisions" not in page:
            continue
        for item in parse_listings(page["revisions"][0]["slots"]["main"]["content"]):
            try:
                spot = {"lat": float(item["lat"]), "lon": float(item["long"])}
            except (KeyError, ValueError):
                continue
            # The distance test also drops namesakes such as Rome, Georgia.
            if not item.get("name") or not item.get("content") or km_between(place, spot) > 12:
                continue
            url = item.get("url", "")
            found.append(
                {
                    "kind": item["type"],
                    "name": item["name"][:90],
                    "about": item["content"][:220],
                    **spot,
                    "photo": None,
                    "url": url if url.startswith(("http://", "https://")) else None,
                    "price": item.get("price", "")[:60] or None,
                    "source": "Wikivoyage",
                }
            )
    return found


async def places_for(web: Web, place: dict) -> list[dict]:
    """Sights, food, activities and guide-listed stays around a city, best first."""

    async def source(name: str, fetch) -> list[dict]:
        async def load():
            async with web.wikimedia:
                return await fetch(web, place)

        # Cached per source, so one failing never stores a half-empty result for the other.
        return await web.cache.remember(name, [place["lat"], place["lon"]], 7 * DAY, load)

    results = await asyncio.gather(
        source("wikipedia", _wikipedia_sights),
        source("wikivoyage", _wikivoyage),
        return_exceptions=True,
    )
    errors = [r for r in results if isinstance(r, BaseException)]
    for error in errors:
        log.warning("Place source failed for %s: %r", place["city"], error)
    if len(errors) == len(results):
        raise errors[0]
    return [p for r in results if not isinstance(r, BaseException) for p in r]


def shortlist(places: list[dict], centre: dict, see: int, eat: int, do: int) -> list[dict]:
    """Keep the prompt small: famous sights, then food and activities near the centre."""
    picked = [p for p in places if p["kind"] == "see"][:see]
    for kind, limit in (("eat", eat), ("do", do)):
        nearby = sorted(
            (p for p in places if p["kind"] == kind), key=lambda p: km_between(centre, p)
        )
        # Spread the picks out so every meal is not on the same block.
        pool = nearby[: limit * 4]
        picked += pool[:: max(1, len(pool) // limit)][:limit] if limit else []
    return picked


async def web_search(web: Web, api_key: str, query: str, limit: int = 4) -> list[dict]:
    """Optional live web results through Tavily."""

    async def load():
        data = await web.json(
            "https://api.tavily.com/search",
            method="POST",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"query": query, "max_results": limit, "search_depth": "basic"},
        )
        return [
            {"title": r["title"][:120], "url": r["url"], "text": r["content"][:350]}
            for r in data.get("results", [])
        ]

    return await web.cache.remember("search", [query, limit], DAY // 4, load)
