"""Unit tests for geometry, geocoding and routing services (no network)."""

import requests
from django.test import SimpleTestCase, override_settings

from planner.services import geocoding
from planner.services.errors import (LocationNotFound, RouteNotFound, RoutingUnavailable,
                                     UnsupportedLocation)
from planner.services.geometry import LinearRoute, decode_polyline, encode_polyline, simplify
from planner.services.routing import CallLog, get_route

from .helpers import FakeResponse, osrm_ok, patch_http, straight_route, valhalla_ok

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "t"}}


class GeometryTests(SimpleTestCase):
    def test_polyline_roundtrip(self):
        coords = [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)]
        for precision in (5, 6):
            enc = encode_polyline(coords, precision)
            dec = decode_polyline(enc, precision)
            for (a, b), (c, d) in zip(coords, dec):
                self.assertAlmostEqual(a, c, places=precision - 1)
                self.assertAlmostEqual(b, d, places=precision - 1)
        # Google's reference example (precision 5)
        self.assertEqual(encode_polyline(coords, 5), "_p~iF~ps|U_ulLnnqC_mqNvxq`@")

    def test_projection_on_straight_line(self):
        coords, miles = straight_route()
        line = LinearRoute(coords, provider_miles=miles * 1.1)   # provider says 10% longer
        mid_lon = -95.0
        proj = line.project_points({"on": (39.0, mid_lon), "off": (39.05, mid_lon),
                                    "far": (39.5, mid_lon)}, max_offset_mi=5)
        self.assertNotIn("far", proj)                                   # ~34.5 mi away
        self.assertAlmostEqual(proj["on"].offset_mi, 0.0, places=6)
        self.assertAlmostEqual(proj["off"].offset_mi, 0.05 * 69.09, delta=0.05)
        self.assertAlmostEqual(proj["on"].route_mile, line.miles / 2, delta=0.01)   # scaled position

    def test_point_at(self):
        coords, miles = straight_route()
        line = LinearRoute(coords)
        lat, lon = line.point_at(miles / 2)
        self.assertAlmostEqual(lon, -95.0, places=6)

    def test_simplify_straight_line_keeps_endpoints_only(self):
        coords, _ = straight_route()
        self.assertEqual(simplify(coords, 0.01), [coords[0], coords[-1]])


@override_settings(CACHES=LOCMEM)
class GeocodingTests(SimpleTestCase):
    def test_city_state_resolves_locally_without_calls(self):
        calls = CallLog()
        loc = geocoding.resolve("Chicago, IL", calls, "start")
        self.assertEqual(loc.method, "census_gazetteer")
        self.assertAlmostEqual(loc.lat, 41.84, delta=0.1)
        self.assertEqual(calls.geocoding, 0)

    def test_full_state_name_and_saint_abbreviation(self):
        loc = geocoding.resolve("St. Louis, Missouri", CallLog(), "start")
        self.assertEqual(loc.state, "MO")
        self.assertAlmostEqual(loc.lon, -90.25, delta=0.1)

    def test_coordinates_string_and_object(self):
        a = geocoding.resolve("39.1,-94.6", CallLog(), "start")
        b = geocoding.resolve({"lat": 39.1, "lon": -94.6}, CallLog(), "start")
        self.assertEqual((a.lat, a.lon), (b.lat, b.lon))
        self.assertEqual(a.method, "coordinates")

    def test_alaska_and_hawaii_are_unsupported(self):
        for q in ("Anchorage, AK", "Honolulu, HI"):
            with self.assertRaises(UnsupportedLocation):
                geocoding.resolve(q, CallLog(), "start")

    def test_foreign_coordinates_are_unsupported(self):
        with self.assertRaises(UnsupportedLocation):
            geocoding.resolve("51.5,-0.12", CallLog(), "start")        # London
        with self.assertRaises(UnsupportedLocation):
            geocoding.resolve("47.0,-75.0", CallLog(), "start")        # Quebec (inside bbox)

    def test_coordinates_on_either_side_of_international_borders(self):
        for us, foreign, state in (("42.3314,-83.0458", "42.3149,-83.0364", "MI"),
                                   ("31.7619,-106.485", "31.6904,-106.4245", "TX")):
            with self.subTest(state=state):
                calls = CallLog()
                self.assertEqual(geocoding.resolve(us, calls, "start").state, state)
                with self.assertRaises(UnsupportedLocation):
                    geocoding.resolve(foreign, calls, "start")
                self.assertEqual(calls.geocoding, 0)

    @override_settings(GEOCODING={"NOMINATIM_ENABLED": False, "NOMINATIM_URL": ""})
    def test_unknown_text_without_nominatim(self):
        with self.assertRaises(LocationNotFound):
            geocoding.resolve("1600 Pennsylvania Ave NW", CallLog(), "start")


@override_settings(CACHES=LOCMEM, ROUTING={"PROVIDERS": ["osrm", "valhalla"], "OSRM_URL": "http://o",
                                          "VALHALLA_URL": "http://v", "TIMEOUT_SECONDS": 1,
                                          "USER_AGENT": "test"})
class RoutingTests(SimpleTestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.coords, self.miles = straight_route()

    def test_single_call_then_cache(self):
        with patch_http(osrm_ok(self.coords, self.miles)) as m:
            calls = CallLog()
            r = get_route((39.0, -100.0), (39.0, -90.0), calls)
            self.assertEqual((r.provider, calls.routing, r.cached), ("osrm", 1, False))
            calls2 = CallLog()
            r2 = get_route((39.0, -100.0), (39.0, -90.0), calls2)
            self.assertEqual((calls2.routing, r2.cached), (0, True))
            self.assertEqual(m.call_count, 1)

    def test_fallback_to_valhalla_on_outage(self):
        with patch_http(FakeResponse(503), valhalla_ok(self.coords, self.miles)):
            calls = CallLog()
            r = get_route((39.0, -100.0), (39.0, -90.0), calls)
            self.assertEqual((r.provider, calls.routing), ("valhalla", 2))

    def test_timeout_then_all_fail(self):
        with patch_http(requests.Timeout(), FakeResponse(502)):
            with self.assertRaises(RoutingUnavailable):
                get_route((39.0, -100.0), (39.0, -90.0), CallLog())

    def test_no_route(self):
        with patch_http(FakeResponse(200, {"code": "NoRoute", "routes": []})):
            with self.assertRaises(RouteNotFound):
                get_route((39.0, -100.0), (39.0, -90.0), CallLog())
