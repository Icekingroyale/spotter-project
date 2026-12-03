"""Tests for the CSV loader and the station-matching rules (synthetic data)."""

import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from stations import pipeline
from stations.geo import norm_city
from stations.pipeline import AtpFeature, CsvStation, Matcher


def feat(spider, ref, city, state, lat, lon, brand=""):
    return AtpFeature(spider, ref, pipeline._store_number(ref), brand, brand, city, state, lat, lon)


def csv_station(name, city, state, oid=1):
    return CsvStation(opis_id=oid, names=[name], address="I-80, EXIT 1", city=city, state=state,
                      rack_id=1, prices=[3.0])


# Census internal point of Joliet, IL is about (41.52, -88.15)
JOLIET = (41.52, -88.15)


class NormalisationTests(SimpleTestCase):
    def test_city_normalisation(self):
        self.assertEqual(norm_city("St. Louis"), norm_city("SAINT LOUIS"))
        self.assertEqual(norm_city("Mc Calla"), norm_city("McCalla"))
        self.assertEqual(norm_city("Du Bois "), norm_city("DuBois"))

    def test_store_number_parsing(self):
        self.assertEqual(pipeline._store_number("0014"), 14)
        self.assertEqual(pipeline._store_number("4464_fuel"), 4464)
        self.assertEqual(pipeline._store_number("45408_SHOP"), 45408)
        self.assertIsNone(pipeline._store_number("https://x/#16003787-AutomotiveBusiness"))
        self.assertEqual(pipeline.csv_store_number("PILOT TRAVEL CENTER #1243"), 1243)
        self.assertEqual(pipeline.csv_store_number("SHEETZ #048"), 48)

    def test_place_name_cleaning(self):
        self.assertEqual(pipeline.clean_place_name("Abbeville city"), ["Abbeville"])
        self.assertIn("Nashville", pipeline.clean_place_name(
            "Nashville-Davidson metropolitan government (balance)"))

    def test_brand_rules(self):
        self.assertEqual(pipeline.brand_for("LOVES TRAVEL STOP #766").key, "loves")
        self.assertEqual(pipeline.brand_for("PETRO STOPPING CENTER #348").key, "ta_petro")
        self.assertIsNone(pipeline.brand_for("PETRO-CARD 24"))
        self.assertIsNone(pipeline.brand_for("WOODSHED OF BIG CABIN"))

    def test_independent_petro_names_are_distinct_from_ta_petro(self):
        self.assertEqual(pipeline.brand_for("PETRO SERVE USA").key, "petro_serve")
        self.assertIsNone(pipeline.brand_for("PETRO PLAZA"))
        self.assertIsNone(pipeline.brand_for("PETRO MART #45"))


class MatcherTests(SimpleTestCase):
    def matcher(self, *features):
        by_spider = {}
        for f in features:
            by_spider.setdefault(f.spider, []).append(f)
        return Matcher(by_spider)

    def test_store_number_match_near_city_is_high(self):
        m = self.matcher(feat("loves_us", "766", "Joliet", "IL", JOLIET[0] + 0.02, JOLIET[1]))
        r = m.match(csv_station("LOVES TRAVEL STOP #766", "Joliet", "IL"))
        self.assertEqual((r.confidence, r.method), ("high", "brand_store_number"))

    def test_ambiguous_petro_name_requires_matching_store_number(self):
        m = self.matcher(feat("travelcenters_of_america_us", "398", "Joliet", "IL", *JOLIET))
        matching = m.match(csv_station("Petro Joliet #398", "Joliet", "IL"))
        different = m.match(csv_station("Petro Joliet #394", "Joliet", "IL"))
        self.assertEqual(matching.confidence, "high")
        self.assertEqual((different.confidence, different.method), ("none", "brand_identity_unverified"))

    def test_store_number_far_from_city_is_rejected(self):
        m = self.matcher(feat("loves_us", "766", "Somewhere", "IL", 40.0, -89.0))   # ~110 mi away
        r = m.match(csv_station("LOVES TRAVEL STOP #766", "Joliet", "IL"))
        self.assertEqual((r.confidence, r.method), ("none", "store_number_location_conflict"))

    def test_store_number_in_other_state_does_not_match(self):
        m = self.matcher(feat("loves_us", "766", "Joliet", "IN", *JOLIET))
        self.assertEqual(m.match(csv_station("LOVES TRAVEL STOP #766", "Joliet", "IL")).confidence, "none")

    def test_unique_brand_in_city_is_medium(self):
        m = self.matcher(feat("quiktrip_us", "https://qt/1", "Joliet", "IL", *JOLIET))
        r = m.match(csv_station("QUIKTRIP #7203", "Joliet", "IL"))
        self.assertEqual((r.confidence, r.method), ("medium", "brand_unique_in_city"))

    def test_two_brand_stores_in_city_is_ambiguous(self):
        m = self.matcher(feat("quiktrip_us", "a", "Joliet", "IL", *JOLIET),
                         feat("quiktrip_us", "b", "Joliet", "IL", JOLIET[0] + 0.05, JOLIET[1]))
        r = m.match(csv_station("QUIKTRIP #7203", "Joliet", "IL"))
        self.assertEqual((r.confidence, r.method), ("none", "brand_ambiguous_in_city"))

    def test_only_store_with_different_number_is_a_conflict(self):
        m = self.matcher(feat("kwik_trip", "100", "Joliet", "IL", *JOLIET))
        r = m.match(csv_station("KWIK TRIP #796", "Joliet", "IL"))
        self.assertEqual((r.confidence, r.method), ("none", "store_number_conflict"))

    def test_independent_and_canadian_stations_are_not_located(self):
        m = self.matcher()
        self.assertEqual(m.match(csv_station("WOODSHED OF BIG CABIN", "Big Cabin", "OK")).method,
                         "no_brand_source")
        self.assertEqual(m.match(csv_station("PILOT #1", "Calgary", "AB")).method, "excluded_non_us")


class CsvLoaderTests(SimpleTestCase):
    def test_duplicates_are_aggregated(self):
        text = ("OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
                "7,A #1,\"I-44, EXIT 283\",Big Cabin,OK,307,3.00\n"
                "7,A #1,\"I-44, EXIT 283\",Big Cabin,OK,307,3.20\n"
                "7,A #1,\"I-44, EXIT 283\",Big Cabin,OK,307,3.20\n"
                "8,B,US-1,Calgary,AB,1,1.50\n")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "f.csv"
            p.write_text(text)
            stations, profile = pipeline.load_fuel_csv(p)
        self.assertEqual(profile["raw_rows"], 4)
        self.assertEqual(profile["exact_duplicate_rows"], 1)
        self.assertEqual(profile["ids_with_conflicting_prices"], 1)
        self.assertEqual(profile["canadian_stations"], 1)
        self.assertAlmostEqual(stations[7].price_mean, (3.0 + 3.2 + 3.2) / 3)
