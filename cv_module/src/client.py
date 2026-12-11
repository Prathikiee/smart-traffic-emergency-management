"""HTTP client for publishing TrafficDensity payloads to the FastAPI backend."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from traffic_contracts import TrafficDensity

logger = logging.getLogger(__name__)


class BackendTelemetryClient:
    """Thin decoupled client keeping cv_module isolated from backend internals."""

    def __init__(
        self,
        backend_url: str = "http://127.0.0.1:8000",
        timeout_sec: float = 5.0,
        trust_env: bool = False,
        max_retries: int = 3,
        retry_backoff_sec: float = 0.5,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.endpoint = f"{backend_url.rstrip('/')}/api/v1/telemetry/cv"
        self.timeout_sec = timeout_sec
        self.trust_env = trust_env
        self.max_retries = max(1, max_retries)
        self.retry_backoff_sec = max(0.0, retry_backoff_sec)
        self._transport = transport

    def send_density(self, payload: TrafficDensity) -> dict[str, Any]:
        """POST ``TrafficDensity`` to ``/api/v1/telemetry/cv`` with safe retries."""
        body = payload.model_dump(mode="json")
        last_exc: Exception | None = None

        for attempt in range(self.max_retries):
            try:
                client_kwargs: dict[str, Any] = {
                    "timeout": self.timeout_sec,
                    "trust_env": self.trust_env,
                }
                if self._transport is not None:
                    client_kwargs["transport"] = self._transport

                with httpx.Client(**client_kwargs) as client:
                    resp = client.post(self.endpoint, json=body)
                    if 400 <= resp.status_code < 500:
                        resp.raise_for_status()
                    resp.raise_for_status()
                    data: dict[str, Any] = resp.json()
                    logger.info(
                        "Telemetry sent to %s (status=%d, intersection=%s, frame=%d, accepted=%s)",
                        self.endpoint,
                        resp.status_code,
                        payload.intersection_id,
                        payload.frame_id,
                        data.get("accepted"),
                    )
                    return data
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                logger.warning(
                    "Telemetry POST to %s returned HTTP %d: %s",
                    self.endpoint,
                    exc.response.status_code,
                    exc.response.text,
                )
                if 400 <= exc.response.status_code < 500:
                    raise
            except httpx.RequestError as exc:
                last_exc = exc

            if attempt < self.max_retries - 1 and self.retry_backoff_sec > 0:
                delay = self.retry_backoff_sec * (2**attempt)
                logger.warning(
                    "Telemetry POST to %s failed (attempt %d/%d): %s. Retrying in %.2fs.",
                    self.endpoint,
                    attempt + 1,
                    self.max_retries,
                    last_exc,
                    delay,
                )
                time.sleep(delay)

        assert last_exc is not None
        raise last_exc

    def send_density_safe(self, payload: TrafficDensity) -> dict[str, Any] | None:
        """Send telemetry and return ``None`` on connection/HTTP error without crashing."""
        try:
            return self.send_density(payload)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to publish CV telemetry to %s: %s", self.endpoint, exc)
            return None
