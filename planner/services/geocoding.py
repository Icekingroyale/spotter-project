"""Resolve user locations to coordinates with as few external calls as possible.

Accepted inputs (in order of preference):
1. coordinates: ``{"lat": 41.88, "lon": -87.63}`` or the string ``"41.88,-87.63"``
2. ``"City, ST"`` / ``"City, State"`` – resolved locally from the Census
   Gazetteer (32k US places): **zero external calls**
3. anything else (street address, landmark) – Nominatim, cached; one call.

Every resolved point must lie in the contiguous United States; Alaska, Hawaii,
territories and foreign locations get an explicit ``unsupported_location`` error.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from stations.boundaries import state_at
from stations.geo import NON_CONTIGUOUS_STATES, find_place, nearest_place, norm_state

from .errors import LocationNotFound, UnsupportedLocation
from .routing import CallLog

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_nominatim_lock = threading.Lock()
_last_nominatim = 0.0


@dataclass
class ResolvedLocation:
    query: str
    lat: float
    lon: float
    label: str
    method: str          # coordinates | census_gazetteer | nominatim
    state: str | None

    def as_dict(self):
        return {"query": self.query, "lat": round(self.lat, 6), "lon": round(self.lon, 6),
                "label": self.label, "resolved_by": self.method, "state": self.state}


def resolve(value, calls: CallLog, field: str) -> ResolvedLocation:
    if isinstance(value, dict):
        try:
            lat, lon = float(value["lat"]), float(value["lon"])
        except (KeyError, TypeError, ValueError):
            raise LocationNotFound(f"{field}: object must contain numeric 'lat' and 'lon'.", field=field)
        return _check_coords(f"{lat},{lon}", lat, lon, field)

    text = str(value).strip()
    m = _COORD_RE.match(text)
    if m:
        return _check_coords(text, float(m.group(1)), float(m.group(2)), field)

    local = _resolve_city_state(text, field)
    if local:
        return local
    return _nominatim(text, calls, field)


def _check_coords(query: str, lat: float, lon: float, field: str, label: str | None = None,
                  method: str = "coordinates") -> ResolvedLocation:
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise LocationNotFound(f"{field}: coordinates out of range (expected 'lat,lon').", field=field)
    state = state_at(lat, lon)
    if state is None:
        raise UnsupportedLocation(
            f"{field}: {lat:.4f},{lon:.4f} is outside the contiguous United States, "
            "which is the only supported area.", field=field)
    if label is None:
        place, _ = nearest_place(lat, lon, max_mi=60)
        label = (f"near {place.name}, {state}" if place is not None and place.state == state
                 else f"{lat:.4f},{lon:.4f} ({state})")
    return ResolvedLocation(query, lat, lon, label, method, state)


def _resolve_city_state(text: str, field: str) -> ResolvedLocation | None:
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) == 3 and parts[2].upper() in {"USA", "US", "UNITED STATES"}:
        parts = parts[:2]
    if len(parts) != 2:
        return None
    city, state_raw = parts
    state_raw = re.sub(r"\s+\d{5}(-\d{4})?$", "", state_raw)   # "IL 60601"
    state = norm_state(state_raw)
    if state is None:
        return None
    if state in NON_CONTIGUOUS_STATES:
        raise UnsupportedLocation(
            f"{field}: {state} is outside the contiguous United States; only the lower 48 states "
            "and DC are supported (no drivable route / no station coverage).", field=field)
    place = find_place(city, state)
    if place is None:
        return None   # let Nominatim try (e.g. unincorporated communities)
    return ResolvedLocation(text, place.lat, place.lon, f"{place.name}, {place.state}",
                            "census_gazetteer", state)


def _nominatim(text: str, calls: CallLog, field: str) -> ResolvedLocation:
    if not settings.GEOCODING["NOMINATIM_ENABLED"]:
        raise LocationNotFound(f"{field}: '{text}' is not a known 'City, ST' and free-text "
                               "geocoding is disabled. Use 'City, ST' or 'lat,lon'.", field=field)
    key = f"geocode:v1:{text.lower()}"
    hit = cache.get(key)
    if hit is None:
        global _last_nominatim
        with _nominatim_lock:  # public Nominatim policy: max 1 request/second
            wait = 1.0 - (time.monotonic() - _last_nominatim)
            if wait > 0:
                time.sleep(wait)
            t0 = time.perf_counter()
            status = None
            try:
                resp = requests.get(
                    f"{settings.GEOCODING['NOMINATIM_URL'].rstrip('/')}/search",
                    params={"q": text, "format": "jsonv2", "countrycodes": "us", "limit": 1,
                            "addressdetails": 1},
                    headers={"User-Agent": settings.ROUTING["USER_AGENT"]}, timeout=15)
                status = resp.status_code
                resp.raise_for_status()
                results = resp.json()
            except requests.RequestException as e:
                raise LocationNotFound(f"{field}: geocoding service unavailable for '{text}'.",
                                       field=field, reason=str(e))
            finally:
                _last_nominatim = time.monotonic()
                calls.record("geocoding", "nominatim", (time.perf_counter() - t0) * 1000,
                             ok=status == 200, status=status)
        hit = results[0] if results else {}
        cache.set(key, hit)
    if not hit:
        raise LocationNotFound(f"{field}: could not find '{text}' in the United States.", field=field)
    label = hit.get("display_name", text)
    return _check_coords(text, float(hit["lat"]), float(hit["lon"]), field, label=label, method="nominatim")
