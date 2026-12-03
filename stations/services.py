"""In-memory index of located stations.

The database is the source of truth. A planning request can need every located
station near a 3,000-mile polyline. Loading
~2,600 rows once per process and filtering in memory is far faster than
spatial SQL on SQLite and needs no PostGIS. The snapshot is rebuilt after
``import_stations`` runs (and lazily after process restarts).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

from .models import FuelStation

_CONFIDENCE_RANK = {"high": 2, "medium": 1, "none": 0}


@dataclass(frozen=True)
class IndexedStation:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: float
    price_min: float
    price_max: float
    price_observations: int
    lat: float
    lon: float
    confidence: str
    method: str
    source: str
    source_ref: str
    evidence: str


_lock = threading.Lock()
_snapshot: list[IndexedStation] | None = None


def invalidate_station_index() -> None:
    global _snapshot
    with _lock:
        _snapshot = None


def located_stations(min_confidence: str = "medium") -> list[IndexedStation]:
    global _snapshot
    if _snapshot is None:
        with _lock:
            if _snapshot is None:
                qs = (FuelStation.objects.filter(country="US", latitude__isnull=False)
                      .exclude(location_confidence="none"))
                _snapshot = [IndexedStation(
                    s.opis_id, s.name, s.address, s.city, s.state, float(s.price),
                    float(s.price_min), float(s.price_max), s.price_observations,
                    s.latitude, s.longitude, s.location_confidence, s.location_method,
                    s.location_source, s.location_source_ref, s.location_evidence) for s in qs]
    floor = _CONFIDENCE_RANK[min_confidence]
    return [s for s in _snapshot if _CONFIDENCE_RANK[s.confidence] >= floor]
