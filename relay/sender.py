"""POST JSON to webhooks with retries for throttling and transient errors."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)
RETRYABLE = {429, 500, 502, 503, 504}


def post_json(
    url: str,
    payload: dict,
    *,
    attempts: int = 3,
    timeout: float = 10.0,
    opener: Callable[..., Any] = urllib.request.urlopen,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Return the final HTTP status. Raises after the last failed attempt."""
    data = json.dumps(payload).encode("utf-8")
    last_error: Exception | None = None

    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "azure-alert-relay"},
        )
        try:
            with opener(request, timeout=timeout) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE:
                raise
            last_error = exc
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            delay = (
                float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 2 ** (attempt - 1)
            )
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
            delay = 2 ** (attempt - 1)

        if attempt < attempts:
            log.warning("webhook attempt %d failed (%s); retrying in %.1fs", attempt, last_error, delay)
            sleep(min(delay, 10))

    assert last_error is not None
    raise last_error
