"""Provider call helpers and a small normalized result contract."""

from __future__ import annotations

import json
import time
import uuid
from http.client import HTTPResponse
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


TRANSIENT_HTTP_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _response_body(response: HTTPResponse) -> Any:
    raw = response.read().decode("utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def _provider_error(exc: Exception, attempt: int, retries: int) -> RuntimeError:
    if isinstance(exc, HTTPError):
        detail = exc.read().decode("utf-8", errors="replace").strip()
        suffix = f": {detail}" if detail else ""
        return RuntimeError(f"HTTP provider failed ({exc.code}) after {attempt}/{retries + 1} attempts{suffix}")
    return RuntimeError(f"HTTP provider failed after {attempt}/{retries + 1} attempts: {exc}")


def call_http_json_provider(job: dict[str, Any], provider: dict[str, Any]) -> dict[str, Any]:
    """POST a provider-neutral job with bounded retries and trace metadata."""
    url = provider.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ValueError("http_json provider requires an http(s) url")
    headers = provider.get("headers", {})
    if not isinstance(headers, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in headers.items()
    ):
        raise ValueError("http_json provider headers must be a string map")
    timeout = float(provider.get("timeout", 120))
    if timeout <= 0:
        raise ValueError("http_json provider timeout must be positive")
    retries = int(provider.get("retry_attempts", 2))
    if retries < 0 or retries > 5:
        raise ValueError("http_json provider retry_attempts must be between 0 and 5")
    backoff = float(provider.get("retry_backoff", 0.5))
    if backoff < 0 or backoff > 30:
        raise ValueError("http_json provider retry_backoff must be between 0 and 30 seconds")

    request_id = uuid.uuid4().hex
    idempotency_key = str(provider.get("idempotency_key") or job.get("session_id") or request_id)
    request_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Request-ID": request_id,
        "Idempotency-Key": idempotency_key,
        **headers,
    }
    payload = json.dumps(job, ensure_ascii=False).encode("utf-8")
    started = time.monotonic()
    attempts = 0
    while attempts <= retries:
        attempts += 1
        request = Request(url, data=payload, headers=request_headers, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                body = _response_body(response)
            return {
                "status": "completed",
                "provider": {"type": "http_json", "url": url},
                "response": body,
                "provider_meta": {
                    "request_id": request_id,
                    "attempts": attempts,
                    "duration_ms": round((time.monotonic() - started) * 1000, 1),
                },
            }
        except HTTPError as exc:
            if exc.code not in TRANSIENT_HTTP_STATUS or attempts > retries:
                raise _provider_error(exc, attempts, retries) from exc
        except (URLError, TimeoutError) as exc:
            if attempts > retries:
                raise _provider_error(exc, attempts, retries) from exc
        time.sleep(min(backoff * (2 ** (attempts - 1)), 8.0))
    raise RuntimeError("HTTP provider exhausted its retry budget")
