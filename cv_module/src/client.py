"""HTTP client for publishing TrafficDensity payloads to the FastAPI backend."""

import httpx

from traffic_contracts import TrafficDensity


class BackendTelemetryClient:
    """Thin decoupled client keeping cv_module isolated from backend internals."""

    def __init__(
        self,
        backend_url: str = "http://localhost:8000",
        timeout_sec: float = 5.0,
        trust_env: bool = False,
    ) -> None:
        self.endpoint = f"{backend_url.rstrip('/')}/api/v1/telemetry/cv"
        self.timeout_sec = timeout_sec
        self.trust_env = trust_env

    def send_density(self, payload: TrafficDensity) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(self.endpoint, json=payload.model_dump(mode="json"))
            resp.raise_for_status()
            return resp.json()
