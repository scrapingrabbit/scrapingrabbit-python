"""The ScrapingRabbit clients (sync and async). Methods for each endpoint are in _methods.py (generated)."""
import asyncio
import json
import os
import time
from typing import Any, Dict, Optional

import httpx

from ._methods import AsyncMethods, SyncMethods

DEFAULT_BASE_URL = "https://api.scrapingrabbit.com/v1"
_MAX_WAIT_SECONDS = 30.0
# Longer than the API's slowest route class (70 s at the gateway), so the API's own answer arrives first.
DEFAULT_TIMEOUT_SECONDS = 90.0


class ScrapingRabbitError(Exception):
    """The API refused or failed a call. Failed calls are not charged."""

    def __init__(self, message: str, code: str = "UNKNOWN", status: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(f"{code}: {message}")
        self.message = message
        self.code = code
        self.status = status
        self.retry_after = retry_after


def _resolve_key(api_key: Optional[str]) -> str:
    key = api_key or os.environ.get("SCRAPINGRABBIT_API_KEY")
    if not key:
        raise ScrapingRabbitError(
            "No API key. Pass api_key=... or set SCRAPINGRABBIT_API_KEY. Get a free key (1,000 credits, no card) at https://scrapingrabbit.com/login",
            code="MISSING_API_KEY",
        )
    return key


def _clean(query: Dict[str, Optional[str]]) -> Dict[str, str]:
    return {name: str(value) for name, value in query.items() if value not in (None, "")}


def _unwrap(response: httpx.Response) -> Any:
    """The `data` of a successful answer, or a ScrapingRabbitError."""
    try:
        body = response.json()
    except (json.JSONDecodeError, ValueError):
        body = None
    if response.is_success and isinstance(body, dict) and body.get("success") is not False:
        return body.get("data", body)
    retry_header = response.headers.get("retry-after")
    retry_after = float(retry_header) if retry_header and retry_header.replace(".", "", 1).isdigit() else None
    if isinstance(body, dict):
        raise ScrapingRabbitError(str(body.get("message", f"HTTP {response.status_code}")), str(body.get("code", "UNKNOWN")), response.status_code, retry_after)
    raise ScrapingRabbitError(f"HTTP {response.status_code}", "UNKNOWN", response.status_code, retry_after)


def _wait_for(error: ScrapingRabbitError, attempt: int) -> Optional[float]:
    """Seconds to wait before retrying, or None to give up. Only rate limits and server errors are retried."""
    if error.status == 429:
        return min(error.retry_after if error.retry_after is not None else 2.0 ** attempt, _MAX_WAIT_SECONDS)
    if error.status is not None and error.status >= 500:
        return min(2.0 ** attempt, _MAX_WAIT_SECONDS)
    return None


class ScrapingRabbit(SyncMethods):
    """Blocking client. `ScrapingRabbit(api_key).youtube_transcript(url=...)` returns the answer's `data`."""

    def __init__(self, api_key: Optional[str] = None, base_url: str = DEFAULT_BASE_URL, timeout: float = DEFAULT_TIMEOUT_SECONDS, max_retries: int = 2):
        self._max_retries = max_retries
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, headers={"x-api-key": _resolve_key(api_key)})

    def _get(self, path: str, query: Dict[str, Optional[str]]) -> Any:
        # Retrying is safe: a call is charged only when it succeeds.
        for attempt in range(self._max_retries + 1):
            try:
                return _unwrap(self._http.get(path, params=_clean(query)))
            except ScrapingRabbitError as error:
                wait = _wait_for(error, attempt)
                if wait is None or attempt == self._max_retries:
                    raise
                time.sleep(wait)
            except httpx.TransportError as error:
                if attempt == self._max_retries:
                    raise ScrapingRabbitError(f"Could not reach the API: {error}", "NETWORK_ERROR") from error
                time.sleep(min(2.0 ** attempt, _MAX_WAIT_SECONDS))
        raise AssertionError("unreachable")

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ScrapingRabbit":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class AsyncScrapingRabbit(AsyncMethods):
    """Awaitable client with the same methods: `await client.youtube_transcript(url=...)`."""

    def __init__(self, api_key: Optional[str] = None, base_url: str = DEFAULT_BASE_URL, timeout: float = DEFAULT_TIMEOUT_SECONDS, max_retries: int = 2):
        self._max_retries = max_retries
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, headers={"x-api-key": _resolve_key(api_key)})

    async def _get(self, path: str, query: Dict[str, Optional[str]]) -> Any:
        for attempt in range(self._max_retries + 1):
            try:
                return _unwrap(await self._http.get(path, params=_clean(query)))
            except ScrapingRabbitError as error:
                wait = _wait_for(error, attempt)
                if wait is None or attempt == self._max_retries:
                    raise
                await asyncio.sleep(wait)
            except httpx.TransportError as error:
                if attempt == self._max_retries:
                    raise ScrapingRabbitError(f"Could not reach the API: {error}", "NETWORK_ERROR") from error
                await asyncio.sleep(min(2.0 ** attempt, _MAX_WAIT_SECONDS))
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncScrapingRabbit":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()
