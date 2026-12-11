"""V2V broadcast interface stub and target-intersection context helper.

Note:
    This module represents software simulation of V2V alerts only. No real
    DSRC / C-V2X hardware radio support is claimed.
"""

from traffic_contracts import CityTopology, EmergencyAlert, EmergencyRoute, V2VMessage

from .detector import EmergencyDetector, EmergencyDetectorStub, V2VTargetContext


def prepare_v2v_target_context(
    alert: EmergencyAlert,
    topology: CityTopology,
) -> V2VTargetContext:
    """Resolve relevant intersections and road edges for a future V2V broadcast."""
    return EmergencyDetector(topology=topology).build_v2v_target_context(alert)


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


__all__ = [
    "EmergencyDetectorStub",
    "V2VEngineStub",
    "V2VTargetContext",
    "prepare_v2v_target_context",
]
