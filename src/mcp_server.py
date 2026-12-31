"""
TravelBuddy's lookups as an MCP server, for Claude, Cursor and other MCP clients.

Run with:  uv run python -m src.mcp_server
"""

from datetime import date

from mcp.server.fastmcp import FastMCP

from src.core.cache import Cache, RedisStore
from src.core.settings import get_settings
from src.services import toolbox
from src.services.http import Web, make_client

mcp = FastMCP("TravelBuddy")
_web: Web | None = None


def _shared() -> Web:
    global _web
    if _web is None:
        settings = get_settings()
        _web = Web(make_client(), Cache(RedisStore(settings.redis_url) if settings.redis_url else None))
    return _web


@mcp.tool()
async def find_places(city: str, kind: str = "see", country_code: str | None = None) -> list | dict:
    """List real places in a city. kind is 'see', 'eat' or 'do'."""
    return await toolbox.find_places(_shared(), city, kind, country_code)


@mcp.tool()
async def get_weather(city: str, start_date: str, days: int = 3) -> dict:
    """Forecast, or typical weather for dates far ahead. start_date is YYYY-MM-DD."""
    return await toolbox.get_weather(_shared(), city, start_date, days, date.today())


@mcp.tool()
async def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict:
    """Convert money at the latest daily rate."""
    return await toolbox.convert_currency(_shared(), amount, from_currency, to_currency)


if __name__ == "__main__":
    mcp.run()
