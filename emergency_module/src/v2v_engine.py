"""Emergency detection and V2V broadcast interface stubs (no V2V algorithm yet)."""

from traffic_contracts import EmergencyAlert, EmergencyRoute, V2VMessage


class EmergencyDetectorStub:
    """Interface boundary for fusing CV sightings, GPS beacons, and manual dispatches."""

    def evaluate_trigger(self, source: str, raw_event: dict) -> EmergencyAlert | None:
        raise NotImplementedError("Emergency detection fusion will be implemented in Phase 2.")


class V2VEngineStub:
    """Interface boundary for generating cooperative V2V alerts along emergency corridors."""

    def __init__(self, default_radius_m: float = 350.0) -> None:
        self.default_radius_m = default_radius_m

    def generate_alerts(
        self,
        alert: EmergencyAlert,
        route: EmergencyRoute,
    ) -> list[V2VMessage]:
        """Determine affected edges/vehicles within radius_m and produce V2VMessage payloads."""
        raise NotImplementedError("V2V broadcast algorithm will be implemented in Phase 2.")
