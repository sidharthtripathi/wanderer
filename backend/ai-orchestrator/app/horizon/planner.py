"""Find places ahead on the currently selected route."""

from itertools import pairwise
from math import cos, radians
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.conversation.tools import Coordinates

Profile = Literal["driving", "walking"]


class Route(BaseModel):
    destination_id: UUID
    destination_name: str
    profile: Profile
    coordinates: list[tuple[float, float]] = Field(min_length=2)
    distance_m: float = Field(gt=0)
    duration_s: float = Field(gt=0)


class MapboxGeometry(BaseModel):
    type: Literal["LineString"]
    coordinates: list[tuple[float, float]] = Field(min_length=2)


class MapboxRoute(BaseModel):
    geometry: MapboxGeometry
    distance: float = Field(gt=0)
    duration: float = Field(gt=0)


class DirectionsUnavailableError(Exception):
    """The routing provider could not return a usable route."""


async def get_directions(
    token: str,
    origin: Coordinates,
    destination: Coordinates,
    destination_id: UUID,
    destination_name: str,
    profile: Profile,
) -> Route:
    path = f"{origin.lng},{origin.lat};{destination.lng},{destination.lat}"
    async with httpx.AsyncClient(timeout=8) as client:
        try:
            response = await client.get(
                f"https://api.mapbox.com/directions/v5/mapbox/{profile}/{path}",
                params={"access_token": token, "geometries": "geojson", "overview": "full"},
            )
            response.raise_for_status()
            document = response.json()
            route = MapboxRoute.model_validate(document["routes"][0])
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValidationError, ValueError):
            raise DirectionsUnavailableError("No route available for those points.") from None
    return Route(
        destination_id=destination_id,
        destination_name=destination_name,
        profile=profile,
        coordinates=route.geometry.coordinates,
        distance_m=route.distance,
        duration_s=route.duration,
    )


def route_progress(
    route: Route, position: Coordinates, last_progress: float = 0
) -> tuple[float, float]:
    """Return estimated time along the route and the distance from it in metres."""
    metres_per_degree = 111_195
    longitude_scale = metres_per_degree * cos(radians(position.lat))

    def relative(point: tuple[float, float]) -> complex:
        lng, lat = point
        delta_longitude = (lng - position.lng + 180) % 360 - 180
        return complex(delta_longitude * longitude_scale, (lat - position.lat) * metres_per_degree)

    points = [relative(point) for point in route.coordinates]
    lengths = [abs(end - start) for start, end in pairwise(points)]
    total = sum(lengths)
    if total == 0:
        return 0, abs(points[0])

    along = 0.0
    best = (float("inf"), 0.0)
    for start, end, length in zip(points, points[1:], lengths, strict=False):
        if length == 0:
            continue
        delta = end - start
        proportion = max(0.0, min(1.0, -(start * delta.conjugate()).real / (length * length)))
        elapsed = route.duration_s * (along + proportion * length) / total
        if elapsed >= last_progress - 120:
            best = min(best, (abs(start + proportion * delta), elapsed))
        along += length
    return best[1], best[0]
