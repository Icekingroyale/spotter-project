"""Test helpers: fake HTTP responses for the routing providers."""

from unittest import mock

from planner.services.geometry import LinearRoute, encode_polyline


def straight_route(lat=39.0, lon_from=-100.0, lon_to=-90.0, steps=200):
    coords = [(lat, lon_from + (lon_to - lon_from) * i / steps) for i in range(steps + 1)]
    return coords, LinearRoute(coords).geom_miles


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")


def osrm_ok(coords, miles, duration_s=36000):
    return FakeResponse(200, {"code": "Ok", "routes": [{
        "distance": miles * 1609.344, "duration": duration_s,
        "geometry": encode_polyline(coords, 6)}]})


def valhalla_ok(coords, miles, duration_s=36000):
    return FakeResponse(200, {"trip": {"summary": {"length": miles, "time": duration_s},
                                       "legs": [{"shape": encode_polyline(coords, 6)}]}})


def patch_http(*responses):
    """Patch the routing module's HTTP call to return the given responses in order."""
    return mock.patch("planner.services.routing.requests.request", side_effect=list(responses))
