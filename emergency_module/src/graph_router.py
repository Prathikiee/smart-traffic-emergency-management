"""NetworkX dynamic routing interface stub (no routing algorithm implemented yet)."""

from traffic_contracts import CityTopology, EdgeWeight, EmergencyRoute


class DynamicGraphRouterStub:
    """Interface boundary for congestion-aware NetworkX emergency routing."""

    def __init__(self, topology: CityTopology) -> None:
        self.topology = topology

    def compute_route(
        self,
        vehicle_id: str,
        origin_node: str,
        destination_node: str,
        edge_weights: dict[str, EdgeWeight],
        speed_mps: float = 16.0,
    ) -> EmergencyRoute:
        """Compute optimal route using live EdgeWeight travel times."""
        raise NotImplementedError("NetworkX routing algorithm will be implemented in Phase 2.")
