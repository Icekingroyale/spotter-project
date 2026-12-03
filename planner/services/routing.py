"""Driving-route providers (free, key-less public OSM routers).

* OSRM public server (router.project-osrm.org) – primary; car profile.
* Valhalla public server (valhalla1.openstreetmap.de) – fallback on failure.

One successful request = one external call. The fallback is only tried when the
primary errors or times out, so normal operation makes exactly one routing call,
and results are cached (Django cache, file backend) so repeated queries make zero.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import requests
from django.conf import settings
from django.core.cache import cache

from .errors import RouteNotFound, RoutingUnavailable
from .geometry import decode_polyline

log = logging.getLogger("planner")
METERS_PER_MILE = 1609.344
CACHE_VERSION = "route:v1"


@dataclass
class CallLog:
    """Counts outbound HTTP calls made while serving one API request."""
    routing: int = 0
    geocoding: int = 0
    events: list[dict] = field(default_factory=list)

    def record(self, kind: str, provider: str, ms: float, ok: bool, status: int | None = None):
        setattr(self, kind, getattr(self, kind) + 1)
        self.events.append({"kind": kind, "provider": provider, "ms": round(ms, 1), "ok": ok,
                            "status": status})


@dataclass
class RouteResult:
    provider: str
    distance_miles: float
    duration_seconds: float
    polyline6: str
    cached: bool = False

    @property
    def coords(self) -> list[tuple[float, float]]:
        return decode_polyline(self.polyline6, 6)


class _ProviderFailure(Exception):
    pass


def _http(method: str, url: str, calls: CallLog, provider: str, **kw) -> requests.Response:
    t0 = time.perf_counter()
    status = None
    try:
        resp = requests.request(method, url, timeout=settings.ROUTING["TIMEOUT_SECONDS"],
                                headers={"User-Agent": settings.ROUTING["USER_AGENT"]}, **kw)
        status = resp.status_code
        return resp
    except requests.RequestException as e:
        raise _ProviderFailure(f"{provider}: {e.__class__.__name__}") from e
    finally:
        calls.record("routing", provider, (time.perf_counter() - t0) * 1000,
                     ok=status is not None and status < 500, status=status)


def _osrm(a, b, calls: CallLog) -> RouteResult:
    base = settings.ROUTING["OSRM_URL"].rstrip("/")
    url = (f"{base}/route/v1/driving/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
           "?overview=full&geometries=polyline6&steps=false&alternatives=false")
    resp = _http("GET", url, calls, "osrm")
    if resp.status_code >= 500 or resp.status_code == 429:
        raise _ProviderFailure(f"osrm: HTTP {resp.status_code}")
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        if data.get("code") in ("NoRoute", "NoSegment"):
            raise RouteNotFound("No drivable route was found between the two locations.",
                                provider="osrm", provider_code=data.get("code"))
        raise _ProviderFailure(f"osrm: {data.get('code')} {data.get('message', '')}")
    r = data["routes"][0]
    return RouteResult("osrm", r["distance"] / METERS_PER_MILE, r["duration"], r["geometry"])


def _valhalla(a, b, calls: CallLog) -> RouteResult:
    base = settings.ROUTING["VALHALLA_URL"].rstrip("/")
    body = {"locations": [{"lat": a[0], "lon": a[1]}, {"lat": b[0], "lon": b[1]}],
            "costing": "auto", "units": "miles", "directions_type": "none"}
    resp = _http("POST", f"{base}/route", calls, "valhalla", json=body)
    if resp.status_code >= 500 or resp.status_code == 429:
        raise _ProviderFailure(f"valhalla: HTTP {resp.status_code}")
    data = resp.json()
    if resp.status_code >= 400 or "trip" not in data:
        if data.get("error_code") in (442, 443, 171, 170):
            raise RouteNotFound("No drivable route was found between the two locations.",
                                provider="valhalla", provider_code=data.get("error_code"))
        raise _ProviderFailure(f"valhalla: {data.get('error_code')} {data.get('error', '')}")
    trip = data["trip"]
    shape = trip["legs"][0]["shape"]
    return RouteResult("valhalla", trip["summary"]["length"], trip["summary"]["time"], shape)


PROVIDERS = {"osrm": _osrm, "valhalla": _valhalla}


def get_route(a: tuple[float, float], b: tuple[float, float], calls: CallLog) -> RouteResult:
    key = f"{CACHE_VERSION}:{a[0]:.5f},{a[1]:.5f}:{b[0]:.5f},{b[1]:.5f}"
    hit = cache.get(key)
    if hit:
        return RouteResult(**hit, cached=True)
    failures = []
    for name in settings.ROUTING["PROVIDERS"]:
        fn = PROVIDERS.get(name.strip())
        if fn is None:
            continue
        try:
            result = fn(a, b, calls)
        except _ProviderFailure as e:
            log.warning("routing provider failed: %s", e)
            failures.append(str(e))
            continue
        cache.set(key, {"provider": result.provider, "distance_miles": result.distance_miles,
                        "duration_seconds": result.duration_seconds, "polyline6": result.polyline6})
        return result
    raise RoutingUnavailable("All routing providers failed; please retry shortly.", failures=failures)
