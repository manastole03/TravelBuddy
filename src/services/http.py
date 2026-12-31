"""One shared HTTP client plus cache, handed to every data source."""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.core.cache import Cache
from src.core.settings import get_settings

log = logging.getLogger(__name__)


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(25, connect=8),
        follow_redirects=True,
        headers={"User-Agent": get_settings().http_user_agent},
        limits=httpx.Limits(max_connections=40),
    )


@dataclass
class Web:
    client: httpx.AsyncClient
    cache: Cache
    # Wikimedia throttles bursts, and a multi-stop trip would otherwise send one.
    wikimedia: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(1))

    async def json(self, url: str, *, method: str = "GET", attempts: int = 2, **kwargs) -> Any:
        """Fetch JSON, retrying on timeouts, 429 and 5xx, and honouring Retry-After."""
        for attempt in range(1, attempts + 1):
            wait = 0.8 * attempt
            try:
                response = await self.client.request(method, url, **kwargs)
                if response.status_code != 429 and response.status_code < 500:
                    response.raise_for_status()
                    return response.json()
                asked = response.headers.get("retry-after", "")
                wait = min(max(float(asked) if asked.isdigit() else 0, wait), 12)
                error: Exception = httpx.HTTPStatusError(
                    f"HTTP {response.status_code}", request=response.request, response=response
                )
            except httpx.TransportError as transport_error:
                error = transport_error
            if attempt == attempts:
                raise error
            await asyncio.sleep(wait)
