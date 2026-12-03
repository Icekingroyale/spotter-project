"""Local state lookup using the Census cartographic boundary file."""

import gzip
from dataclasses import dataclass
from functools import lru_cache
from xml.etree import ElementTree

from django.conf import settings

from .geo import CONTIGUOUS_STATES


KML = {"k": "http://www.opengis.net/kml/2.2"}
Point = tuple[float, float]
Ring = tuple[Point, ...]


@dataclass(frozen=True)
class StatePolygon:
    state: str
    bounds: tuple[float, float, float, float]
    exterior: Ring
    holes: tuple[Ring, ...]


def _ring(text: str) -> Ring:
    points = []
    for coordinate in text.split():
        lon, lat, *_ = coordinate.split(",")
        points.append((float(lon), float(lat)))
    return tuple(points)


@lru_cache(maxsize=1)
def _state_polygons() -> list[StatePolygon]:
    with gzip.open(settings.DATA_DIR / "us_state_boundaries.kml.gz", "rb") as source:
        document = ElementTree.parse(source)
    polygons = []
    for placemark in document.findall(".//k:Placemark", KML):
        state = placemark.findtext(".//k:SimpleData[@name='STUSPS']", namespaces=KML)
        if state not in CONTIGUOUS_STATES:
            continue
        for polygon in placemark.findall(".//k:Polygon", KML):
            exterior = _ring(polygon.findtext("k:outerBoundaryIs//k:coordinates", namespaces=KML))
            holes = tuple(_ring(node.text)
                          for node in polygon.findall("k:innerBoundaryIs//k:coordinates", KML))
            lons, lats = zip(*exterior)
            polygons.append(StatePolygon(state, (min(lons), min(lats), max(lons), max(lats)),
                                         exterior, holes))
    if {polygon.state for polygon in polygons} != CONTIGUOUS_STATES:
        raise ValueError("The Census boundaries must include all 48 contiguous states and DC.")
    return polygons


def _covers(ring: Ring, lat: float, lon: float) -> bool:
    """Test a closed ring using ray casting, including points on the edge."""
    inside = False
    for (lon_a, lat_a), (lon_b, lat_b) in zip(ring, ring[1:]):
        if not min(lat_a, lat_b) <= lat <= max(lat_a, lat_b):
            continue
        if lat_a == lat_b:
            if min(lon_a, lon_b) <= lon <= max(lon_a, lon_b):
                return True
            continue
        crossing = lon_a + (lat - lat_a) * (lon_b - lon_a) / (lat_b - lat_a)
        if abs(lon - crossing) <= 1e-10:
            return True
        if (lat_a > lat) != (lat_b > lat) and lon < crossing:
            inside = not inside
    return inside


def state_at(lat: float, lon: float) -> str | None:
    """Return the containing lower-48 state or DC, if covered by the boundaries."""
    for polygon in _state_polygons():
        west, south, east, north = polygon.bounds
        if (west <= lon <= east and south <= lat <= north
                and _covers(polygon.exterior, lat, lon)
                and not any(_covers(hole, lat, lon) for hole in polygon.holes)):
            return polygon.state
    return None
