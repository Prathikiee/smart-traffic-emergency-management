"""Canonical city topology Pydantic models shared across all modules."""

from pydantic import BaseModel, ConfigDict, Field

from .enums import Direction


class GeoPoint(BaseModel):
    """2D Cartesian coordinates (meters) with optional WGS84 lat/lon."""

    x: float
    y: float
    lat: float | None = None
    lon: float | None = None


class ApproachConfig(BaseModel):
    """Incoming intersection leg.

    `direction` identifies the compass leg entering the junction (e.g. `N` means
    the northern leg carrying southbound incoming vehicles).
    """

    approach_id: str
    direction: Direction
    incoming_edge_id: str
    lanes: int = Field(default=2, ge=1)
    sumo_lane_ids: list[str] = Field(default_factory=list)


class IntersectionConfig(BaseModel):
    """Canonical traffic intersection node definition."""

    intersection_id: str
    name: str
    position: GeoPoint
    sumo_tls_id: str | None = None
    approaches: list[ApproachConfig]


class RoadEdgeConfig(BaseModel):
    """Directed road segment connecting two intersections.

    `direction` indicates the vehicle travel heading along the edge.
    """

    edge_id: str
    from_intersection: str
    to_intersection: str
    length_m: float = Field(gt=0.0)
    speed_limit_mps: float = Field(default=13.89, gt=0.0)
    lanes: int = Field(default=2, ge=1)
    direction: Direction


class CityTopology(BaseModel):
    """Single source of truth for nodes, edges, and simulation ID mappings."""

    model_config = ConfigDict(extra="forbid")

    city_name: str
    intersections: list[IntersectionConfig]
    edges: list[RoadEdgeConfig]
