"""HTTP client for fetching live network weights and pushing emergency/V2V updates."""

import httpx

from traffic_contracts import EdgeWeight, EmergencyDispatchPayload, V2VMessage


class EmergencyBackendClient:
    """Decoupled client communicating with FastAPI over REST contracts."""

    def __init__(
        self,
        backend_url: str = "http://localhost:8000",
        timeout_sec: float = 5.0,
        trust_env: bool = False,
    ) -> None:
        self.base_url = backend_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.trust_env = trust_env

    def fetch_network_weights(self) -> dict[str, EdgeWeight]:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.get(f"{self.base_url}/api/v1/network/weights")
            resp.raise_for_status()
            return {k: EdgeWeight.model_validate(v) for k, v in resp.json().items()}

    def publish_emergency_telemetry(self, payload: EmergencyDispatchPayload) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(
                f"{self.base_url}/api/v1/emergency/telemetry",
                json=payload.model_dump(mode="json"),
            )
            resp.raise_for_status()
            return resp.json()

    def publish_v2v_alerts(self, messages: list[V2VMessage]) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(
                f"{self.base_url}/api/v1/v2v/alerts",
                json=[m.model_dump(mode="json") for m in messages],
            )
            resp.raise_for_status()
            return resp.json()
