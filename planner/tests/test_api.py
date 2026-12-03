"""End-to-end API tests with a mocked routing provider and synthetic stations.

Route: a straight east-west line at latitude 39.0 from lon -100 to -90 (~537 mi).
Stations sit exactly on the line, so their route mile is a known fraction of L.
"""

from decimal import Decimal
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from planner.services.geometry import LinearRoute, decode_polyline
from stations.models import FuelStation
from stations.services import invalidate_station_index

from .helpers import osrm_ok, patch_http, straight_route

LOCMEM = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "api"}}
ROUTING = {"PROVIDERS": ["osrm", "valhalla"], "OSRM_URL": "http://o", "VALHALLA_URL": "http://v",
           "TIMEOUT_SECONDS": 1, "USER_AGENT": "test"}
URL = "/api/v1/route-plan/"


def make_station(opis_id, lon, price, confidence="high", lat=39.0):
    p = Decimal(str(price))
    return FuelStation.objects.create(
        opis_id=opis_id, name=f"STATION {opis_id}", address="I-70, EXIT 1", city="Testville",
        state="KS", price=p, price_min=p, price_max=p,
        latitude=None if confidence == "none" else lat, longitude=None if confidence == "none" else lon,
        location_confidence=confidence, location_method="test", location_source="test")


@override_settings(CACHES=LOCMEM, ROUTING=ROUTING)
class RoutePlanApiTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        invalidate_station_index()
        self.client = APIClient()
        self.coords, self.L = straight_route()
        make_station(1, -96.0, 3.20)                     # mile 0.4L  (dearer, not used)
        make_station(2, -95.0, 2.90)                     # mile 0.5L
        make_station(3, -94.0, 2.95, confidence="medium")
        make_station(4, -93.0, 1.00, confidence="none")  # unlocated: must be ignored
        make_station(5, -91.0, 2.00)                     # mile 0.9L > 475: not reachable from start

    def tearDown(self):
        invalidate_station_index()

    def post(self, body, *responses):
        responses = responses or (osrm_ok(self.coords, self.L),)
        with patch_http(*responses):
            return self.client.post(URL, body, format="json")

    def test_plan_uses_partial_fill_to_reach_cheaper_unreachable_station(self):
        r = self.post({"start": "39.0,-100.0", "finish": "39.0,-90.0"})
        self.assertEqual(r.status_code, 200, r.content)
        d = r.json()
        fp = d["fuel_plan"]
        self.assertEqual([s["opis_id"] for s in fp["stops"]], [2, 5])
        L = self.L
        pos_b, pos_c = 0.5 * L, 0.9 * L
        buy_b, buy_c = (pos_c - 475) / 10, (L - pos_c) / 10       # gallons
        self.assertAlmostEqual(fp["stops"][0]["gallons_purchased"], buy_b, places=2)
        self.assertEqual(fp["stops"][0]["fill_type"], "partial")
        self.assertAlmostEqual(fp["stops"][1]["gallons_purchased"], buy_c, places=2)
        self.assertAlmostEqual(fp["total_fuel_cost_usd"], round(buy_b * 2.9, 2) + round(buy_c * 2.0, 2), places=2)
        # fuel accounting: start 50 + purchased - consumed = end (reserve 2.5)
        self.assertAlmostEqual(fp["fuel_consumed_gallons"], L / 10, places=2)
        self.assertAlmostEqual(50 + fp["fuel_purchased_gallons"] - fp["fuel_consumed_gallons"],
                               fp["ending_fuel_gallons"], places=2)
        self.assertAlmostEqual(fp["ending_fuel_gallons"], 2.5, places=2)
        self.assertEqual(d["meta"]["external_calls"], {"routing": 1, "geocoding": 0, "total": 1})
        self.assertEqual(d["assumptions"]["min_location_confidence"], "high")
        self.assertEqual(d["optimization"]["corridor_stations_considered"], 3)
        self.assertEqual(d["route"]["geometry"]["type"], "LineString")
        self.assertIn("map_url", d)
        self.assertIn("fewer_stops_alternative", d["optimization"])

    def test_second_identical_request_makes_no_external_calls(self):
        self.post({"start": "39.0,-100.0", "finish": "39.0,-90.0"})
        with patch_http() as m:       # any HTTP attempt would raise StopIteration
            r = self.client.post(URL, {"start": "39.0,-100.0", "finish": "39.0,-90.0"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["meta"]["external_calls"]["total"], 0)
        self.assertTrue(r.json()["meta"]["route_cache_hit"])
        self.assertEqual(m.call_count, 0)

    def test_get_can_opt_into_medium_confidence(self):
        with patch_http(osrm_ok(self.coords, self.L)):
            r = self.client.get(URL, {"start": "39.0,-100.0", "finish": "39.0,-90.0",
                                      "min_confidence": "medium", "geometry": "none"})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["optimization"]["corridor_stations_considered"], 4)
        self.assertNotIn("geometry", r.json()["route"])

    def test_map_serves_the_exact_plan_for_every_geometry_option(self):
        payload = {"start": {"lat": 39, "lon": -100}, "finish": {"lat": 39, "lon": -90},
                   "corridor_miles": 3, "min_confidence": "medium", "stop_penalty_usd": 50}
        for geometry_format in ("geojson", "polyline", "none"):
            with self.subTest(geometry=geometry_format):
                response = self.post({**payload, "geometry": geometry_format})
                self.assertEqual(response.status_code, 200, response.content)
                result = response.json()
                with patch("planner.api.views.plan_trip") as plan_again, patch_http() as upstream:
                    page = self.client.get(urlsplit(result["map_url"]).path)
                self.assertContains(page, 'id="saved-plan"')
                plan_again.assert_not_called()
                upstream.assert_not_called()
                saved = page.context["saved_plan"]
                self.assertEqual(saved["fuel_plan"], result["fuel_plan"])
                self.assertEqual(saved["assumptions"], result["assumptions"])
                self.assertEqual(saved["assumptions"]["min_location_confidence"], "medium")
                self.assertEqual(saved["assumptions"]["corridor_miles"], 3)
                self.assertEqual(saved["assumptions"]["stop_penalty_usd"], 50)
                geometry = saved["route"]["geometry"]
                self.assertEqual(geometry["type"], "LineString")
                if geometry_format == "geojson":
                    self.assertEqual(result["route"]["geometry"], geometry)
                else:
                    self.assertNotIn("geometry", result["route"])
                    if geometry_format == "polyline":
                        decoded = decode_polyline(result["route"]["geometry_polyline6"])
                        self.assertEqual(decoded, [(lat, lon) for lon, lat in geometry["coordinates"]])
                    else:
                        self.assertNotIn("geometry_points", result["route"])

    def test_short_trip_needs_no_stop(self):
        coords = [(39.0, -100.0 + i * 0.05) for i in range(81)]       # ~215 mi
        miles = LinearRoute(coords).geom_miles
        r = self.post({"start": "39.0,-100.0", "finish": "39.0,-96.0"}, osrm_ok(coords, miles))
        self.assertEqual(r.status_code, 200)
        fp = r.json()["fuel_plan"]
        self.assertEqual((fp["number_of_stops"], fp["total_fuel_cost_usd"], fp["fuel_purchased_gallons"]),
                         (0, 0, 0))
        self.assertAlmostEqual(fp["ending_fuel_gallons"], 50 - miles / 10, places=2)

    def test_infeasible_route_returns_422_with_location(self):
        FuelStation.objects.all().delete()
        make_station(6, -99.5, 3.0)        # mile ~0.05L; the remaining ~510 mi exceed 475
        invalidate_station_index()
        r = self.post({"start": "39.0,-100.0", "finish": "39.0,-90.0"})
        self.assertEqual(r.status_code, 422)
        err = r.json()["error"]
        self.assertEqual(err["code"], "no_feasible_fuel_plan")
        self.assertAlmostEqual(err["details"]["stranded_after_route_mile"], 0.05 * self.L, delta=0.5)
        self.assertIn("lat", err["details"]["stranded_near"])

    def test_validation_errors(self):
        cases = [({"start": "Chicago, IL"}, "finish"),
                 ({"start": "", "finish": "Denver, CO"}, "start"),
                 ({"start": "Chicago, IL", "finish": "Denver, CO", "corridor_miles": 99}, "corridor_miles"),
                 ({"start": "Chicago, IL", "finish": "Chicago, IL"}, "finish"),
                 ({"start": {"lat": "x"}, "finish": "Denver, CO"}, "start")]
        for body, field in cases:
            r = self.client.post(URL, body, format="json")
            self.assertEqual(r.status_code, 400, body)
            self.assertEqual(r.json()["error"]["code"], "validation_error")
            self.assertIn(field, r.json()["error"]["details"])

    def test_unsupported_location(self):
        r = self.client.post(URL, {"start": "Anchorage, AK", "finish": "Seattle, WA"}, format="json")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "unsupported_location")

    def test_foreign_coordinates_rejected_before_routing(self):
        for field, point in (("start", "43.6532,-79.3832"),
                             ("finish", {"lat": 31.6904, "lon": -106.4245})):
            with self.subTest(field=field), patch_http() as upstream:
                payload = {"start": "Chicago, IL", "finish": "Denver, CO", field: point}
                r = self.client.post(URL, payload, format="json")
                self.assertEqual(r.status_code, 422)
                self.assertEqual(r.json()["error"]["code"], "unsupported_location")
                self.assertEqual(r.json()["error"]["details"]["field"], field)
                upstream.assert_not_called()

    def test_routing_outage_returns_503(self):
        from .helpers import FakeResponse
        r = self.post({"start": "39.0,-100.0", "finish": "39.0,-90.0"}, FakeResponse(503), FakeResponse(503))
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["error"]["code"], "routing_provider_unavailable")

    def test_stop_penalty_option_is_reported(self):
        r = self.post({"start": "39.0,-100.0", "finish": "39.0,-90.0", "stop_penalty_usd": 50})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["assumptions"]["stop_penalty_usd"], 50)
        self.assertEqual(d["fuel_plan"]["number_of_stops"], 1)   # one stop beats two at $50 each


class AuxEndpointTests(TestCase):
    def setUp(self):
        make_station(10, -95.0, 3.0)
        make_station(11, -94.0, 3.1, confidence="none")

    def test_health(self):
        r = APIClient().get("/api/v1/health/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["stations"]["located_high_confidence"], 1)
        self.assertEqual(r.json()["stations"]["unlocated_excluded"], 1)

    def test_station_list_filters(self):
        r = APIClient().get("/api/v1/stations/", {"state": "ks", "located": "true"})
        self.assertEqual(r.json()["count"], 1)
        self.assertEqual(r.json()["results"][0]["opis_id"], 10)

    def test_map_page_renders(self):
        r = self.client.get("/map/?start=Chicago,%20IL&finish=Denver,%20CO")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "leaflet@1.9.4")

    def test_expired_map_link_displays_planning_form(self):
        response = self.client.get(f"/map/{uuid4()}/")
        self.assertContains(response, "This saved route has expired")
        self.assertContains(response, "Plan route")
