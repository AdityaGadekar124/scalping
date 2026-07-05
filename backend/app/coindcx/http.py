"""Shared HTTP plumbing for CoinDCX: retries, backoff, rate-limit handling."""
from __future__ import annotations

import asyncio
import logging
import random

import httpx

log = logging.getLogger("coindcx.http")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


async def request_with_backoff(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_retries: int = 4,
    base_delay: float = 0.75,
    **kwargs,
) -> httpx.Response:
    """Issue a request, retrying on 429/5xx/network errors with jittered
    exponential backoff. Honors Retry-After when the exchange sends one.
    """
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            resp = await client.request(method, url, **kwargs)
            if resp.status_code not in RETRYABLE_STATUS:
                resp.raise_for_status()
                return resp
            retry_after = resp.headers.get("Retry-After")
            delay = float(retry_after) if retry_after else base_delay * (2**attempt)
            log.warning("HTTP %s from %s, retry %d/%d in %.1fs",
                        resp.status_code, url, attempt + 1, max_retries, delay)
        except httpx.HTTPStatusError:
            raise  # non-retryable 4xx
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
            delay = base_delay * (2**attempt)
            log.warning("network error on %s (%s), retry %d/%d in %.1fs",
                        url, exc, attempt + 1, max_retries, delay)
        if attempt < max_retries:
            await asyncio.sleep(delay + random.uniform(0, 0.25))
    raise last_exc or RuntimeError(f"exhausted retries for {url}")
