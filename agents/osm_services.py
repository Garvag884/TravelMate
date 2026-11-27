"""Small, cached, keyless client for public OpenStreetMap data services."""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

import requests

USER_AGENT = "TravelMate/0.2 (https://github.com/Garvag884/TravelMate)"
OVERPASS_URL = os.getenv("OVERPASS_URL", "https://overpass.private.coffee/api/interpreter").strip()
DEFAULT_FALLBACK = (
    "https://overpass.private.coffee/api/interpreter"
    if "overpass-api.de" in OVERPASS_URL
    else "https://overpass-api.de/api/interpreter"
)
OVERPASS_FALLBACK_URL = os.getenv("OVERPASS_FALLBACK_URL", DEFAULT_FALLBACK).strip()
CACHE_TTL_SECONDS = 6 * 60 * 60
MAX_CACHE_ENTRIES = 500
_cache: dict[str, tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def cached_data(key: str, fetch: Callable[[], Any], ttl: int = CACHE_TTL_SECONDS) -> Any:
    """Cache successful map lookups in process memory; expired entries are pruned."""
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and entry[0] > now:
            return entry[1]
    value = fetch()
    with _cache_lock:
        now = time.monotonic()
        for expired_key in [name for name, (expires, _) in _cache.items() if expires <= now]:
            _cache.pop(expired_key, None)
        if key not in _cache and len(_cache) >= MAX_CACHE_ENTRIES:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (now + ttl, value)
    return value


def overpass_json(query: str, timeout: int = 8) -> dict:
    """Query a keyless public Overpass instance, with one polite outage fallback.

    A 429/406 response is never retried immediately; respect the instance's
    back-off instruction instead of shifting load to another public server.
    """
    endpoints = list(dict.fromkeys(url for url in (OVERPASS_URL, OVERPASS_FALLBACK_URL) if url))
    last_error = None
    for endpoint in endpoints:
        try:
            response = requests.post(
                endpoint, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=timeout
            )
            if response.status_code in {406, 429}:
                response.raise_for_status()
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError("Overpass returned a non-object response")
            return result
        except requests.HTTPError as exc:
            last_error = exc
            status = exc.response.status_code if exc.response is not None else None
            if status in {406, 429} or status is None or status < 500:
                raise
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
        except ValueError:
            raise
    if last_error:
        raise last_error
    raise requests.RequestException("No Overpass endpoint is configured")
