"""HTTP client for fetching live network weights and pushing emergency/V2V updates."""

import httpx

from traffic_contracts import (
    CVEmergencySightingRequest,
    EdgeWeight,
    EmergencyDispatchPayload,
    EmergencyLifecycleUpdate,
    V2VMessage,
)


class EmergencyBackendClient:
    """Decoupled client communicating with FastAPI over REST contracts."""

    def __init__(
        self,
        backend_url: str = "http://127.0.0.1:8000",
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

    def fetch_active_emergencies(self) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.get(f"{self.base_url}/api/v1/emergency/active")
            resp.raise_for_status()
            return resp.json()

    def publish_cv_sightings(self, payload: CVEmergencySightingRequest) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(
                f"{self.base_url}/api/v1/emergency/sightings",
                json=payload.model_dump(mode="json"),
            )
            resp.raise_for_status()
            return resp.json()

    def activate_emergency(
        self,
        identifier: str,
        reason: str | None = None,
        *,
        destination_node: str | None = None,
        origin_node: str | None = None,
        speed_mps: float | None = None,
    ) -> dict:
        body = EmergencyLifecycleUpdate(
            reason=reason,
            origin_node=origin_node,
            destination_node=destination_node,
            speed_mps=speed_mps,
        ).model_dump(mode="json")
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(
                f"{self.base_url}/api/v1/emergency/{identifier}/activate",
                json=body,
            )
            resp.raise_for_status()
            return resp.json()

    def resolve_emergency(self, identifier: str, reason: str | None = None) -> dict:
        body = EmergencyLifecycleUpdate(reason=reason).model_dump(mode="json")
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.post(
                f"{self.base_url}/api/v1/emergency/{identifier}/resolve",
                json=body,
            )
            resp.raise_for_status()
            return resp.json()

    def fetch_emergency_route(self, identifier: str) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.get(f"{self.base_url}/api/v1/emergency/{identifier}/route")
            resp.raise_for_status()
            return resp.json()

    def fetch_v2v_status(self, limit: int = 50) -> dict:
        with httpx.Client(timeout=self.timeout_sec, trust_env=self.trust_env) as client:
            resp = client.get(
                f"{self.base_url}/api/v1/v2v/status",
                params={"limit": limit},
            )
            resp.raise_for_status()
            return resp.json()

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
