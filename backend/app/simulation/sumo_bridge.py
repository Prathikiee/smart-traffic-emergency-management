"""Optional Eclipse SUMO / TraCI bridge stub (requires SUMO installed on host)."""


class SumoBridge:
    """Placeholder closed-loop TraCI adapter; keep decoupled from core FastAPI startup."""

    def __init__(self, sumocfg_path: str | None = None) -> None:
        self.sumocfg_path = sumocfg_path
        self.connected = False

    def is_available(self) -> bool:
        try:
            import traci  # type: ignore  # noqa: F401
            return True
        except ImportError:
            return False
