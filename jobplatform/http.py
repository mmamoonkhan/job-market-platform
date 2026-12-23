"""HTTP helper: one place for timeouts, retries and readable errors."""

from __future__ import annotations

import logging
import time

import requests

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


class IngestionError(RuntimeError):
    """Raised when an API call fails for good (after retries, or a non-retryable error)."""


def request_with_retry(
    session,
    method: str,
    url: str,
    *,
    retries: int = 4,
    backoff: float = 1.0,
    sleep=time.sleep,
    **kwargs,
):
    """Send a request, retrying on rate limits (429), server errors and network failures.

    Error messages deliberately never include query parameters or headers, so API keys
    cannot leak into logs.
    """
    kwargs.setdefault("timeout", 30)
    last_error = "no attempt made"
    for attempt in range(retries + 1):
        retry_after = None
        try:
            resp = session.request(method, url, **kwargs)
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}"
        else:
            if resp.status_code < 400:
                return resp
            last_error = f"HTTP {resp.status_code}: {(resp.text or '')[:200]}"
            if resp.status_code not in RETRY_STATUSES:
                raise IngestionError(f"{method} {url} failed: {last_error}")
            retry_after = resp.headers.get("Retry-After")

        if attempt < retries:
            try:
                delay = float(retry_after) if retry_after is not None else backoff * 2**attempt
            except ValueError:
                delay = backoff * 2**attempt
            log.warning("%s %s -> %s; retrying in %.1fs", method, url, last_error, delay)
            sleep(delay)
    raise IngestionError(f"{method} {url} failed after {retries + 1} attempts: {last_error}")
