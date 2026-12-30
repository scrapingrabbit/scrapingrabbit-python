"""The ScrapingRabbit clients (sync and async). Methods for each endpoint are in _methods.py (generated)."""
import asyncio
import json
import os
import re
import time
from typing import Any, Callable, Dict, Iterator, Optional

import httpx

from ._methods import AsyncMethods, SyncMethods

DEFAULT_BASE_URL = "https://api.scrapingrabbit.com/v1"
_MAX_BACKOFF_SECONDS = 30.0
# The longest Retry-After that is waited for: the 60 seconds of the per-minute limit.
_MAX_RETRY_AFTER_SECONDS = 60.0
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
    key = api_key or os.environ.get("SCRAPINGRABBIT_API_KEY") or ""
    if isinstance(key, bytes):  # not what the type says, but it has always worked
        key = key.decode("latin-1")
    key = key.strip()
    if not key:
        raise ScrapingRabbitError(
            "No API key. Pass api_key=... or set SCRAPINGRABBIT_API_KEY. Get a free key (1,000 credits, no card) at https://scrapingrabbit.com/login",
            code="MISSING_API_KEY",
        )
    if re.search(r"[^\x21-\x7e]", key):
        raise ScrapingRabbitError(
            "The API key has a line break, a space or another character that no key has. Copy the key again (it starts with sr_live_). Nothing was sent.",
            code="INVALID_API_KEY",
        )
    return key


def _key_hider(http: Any) -> Callable[[str], str]:
    """Replaces the client's key in a text. Passed around in place of the key, so that no local variable holds it."""
    return lambda text: text.replace(http.headers["x-api-key"], "[key]")


def _texts(error: Optional[BaseException]) -> Iterator[str]:
    """str() and repr() of an error and of every error behind it."""
    todo, seen = [error], set()
    while todo:
        current = todo.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield str(current)
        yield repr(current)
        todo += [current.__cause__, current.__context__]


def _final_error(error: Exception, hide: Callable[[str], str]) -> Optional[ScrapingRabbitError]:
    """What to raise for an error of the HTTP library, or None to let the error itself through. Never holds the key."""
    holds_key = any(hide(text) != text for text in _texts(error))
    if not holds_key and not isinstance(error, httpx.TransportError):
        return None
    failure = ScrapingRabbitError(f"Could not reach the API: {hide(str(error))}", "NETWORK_ERROR")
    if not holds_key:
        failure.__cause__ = error
    return failure


def _clean(query: Dict[str, Optional[str]]) -> Dict[str, str]:
    return {name: str(value) for name, value in query.items() if value not in (None, "")}


def _unwrap(response: httpx.Response, hide: Callable[[str], str]) -> Any:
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
        raise ScrapingRabbitError(hide(str(body.get("message", f"HTTP {response.status_code}"))), hide(str(body.get("code", "UNKNOWN"))), response.status_code, retry_after)
    raise ScrapingRabbitError(f"HTTP {response.status_code}", "UNKNOWN", response.status_code, retry_after)


def _wait_for(error: ScrapingRabbitError, attempt: int) -> Optional[float]:
    """Seconds to wait before retrying, or None to give up. Only rate limits and server errors are retried."""
    if error.status is None or not (error.status == 429 or error.status >= 500):
        return None
    if error.retry_after is None:
        return min(2.0 ** attempt, _MAX_BACKOFF_SECONDS)
    # Asking sooner than the API said only earns another refusal. A longer wait is for the caller to decide.
    return error.retry_after if error.retry_after <= _MAX_RETRY_AFTER_SECONDS else None


class ScrapingRabbit(SyncMethods):
    """Blocking client. `ScrapingRabbit(api_key).youtube_transcript(url=...)` returns the answer's `data`."""

    def __init__(self, api_key: Optional[str] = None, base_url: str = DEFAULT_BASE_URL, timeout: float = DEFAULT_TIMEOUT_SECONDS, max_retries: int = 2):
        self._max_retries = max_retries
        # The API never redirects.
        self._http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, headers={"x-api-key": _resolve_key(api_key)}, follow_redirects=False)

    def _get(self, path: str, query: Dict[str, Optional[str]]) -> Any:
        # Retrying is safe: a call is charged only when it succeeds.
        hide = _key_hider(self._http)
        for attempt in range(self._max_retries + 1):
            try:
                return _unwrap(self._http.get(path, params=_clean(query)), hide)
            except ScrapingRabbitError as error:
                wait = _wait_for(error, attempt)
                if wait is None or attempt == self._max_retries:
                    raise
                time.sleep(wait)
                continue
            except Exception as error:
                if isinstance(error, httpx.TransportError) and attempt < self._max_retries:
                    time.sleep(min(2.0 ** attempt, _MAX_BACKOFF_SECONDS))
                    continue
                failure = _final_error(error, hide)
                if failure is None:
                    raise
            # Outside the except block, so Python does not attach the library's error to this one.
            raise failure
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
        # The API never redirects.
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, headers={"x-api-key": _resolve_key(api_key)}, follow_redirects=False)

    async def _get(self, path: str, query: Dict[str, Optional[str]]) -> Any:
        hide = _key_hider(self._http)
        for attempt in range(self._max_retries + 1):
            try:
                return _unwrap(await self._http.get(path, params=_clean(query)), hide)
            except ScrapingRabbitError as error:
                wait = _wait_for(error, attempt)
                if wait is None or attempt == self._max_retries:
                    raise
                await asyncio.sleep(wait)
                continue
            except Exception as error:
                if isinstance(error, httpx.TransportError) and attempt < self._max_retries:
                    await asyncio.sleep(min(2.0 ** attempt, _MAX_BACKOFF_SECONDS))
                    continue
                failure = _final_error(error, hide)
                if failure is None:
                    raise
            # Outside the except block, so Python does not attach the library's error to this one.
            raise failure
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncScrapingRabbit":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()
