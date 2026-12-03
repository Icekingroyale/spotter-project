"""Build the place lookup and station geocodes from their source files.

    python manage.py build_geodata --download

Downloads (once) the Census Gazetteer and the All the Places brand files into
``data/raw/``, then writes ``data/us_places.csv``, ``data/station_geocodes.csv``
and ``data/geodata_report.json``. Re-running without --download is offline.
"""

import json
import time
from collections import Counter

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from stations import geo, pipeline

GAZETTEER_URL = ("https://www2.census.gov/geo/docs/maps-data/data/gazetteer/"
                 "2024_Gazetteer/2024_Gaz_place_national.zip")


class Command(BaseCommand):
    help = "Build us_places.csv and station_geocodes.csv from Census + All the Places data"

    def add_arguments(self, parser):
        parser.add_argument("--download", action="store_true", help="fetch missing raw files")
        parser.add_argument("--csv", default=str(settings.DATA_DIR / "fuel-prices-for-be-assessment.csv"))

    def handle(self, *args, **opts):
        raw = settings.DATA_DIR / "raw"
        (raw / "atp").mkdir(parents=True, exist_ok=True)
        (raw / "census").mkdir(parents=True, exist_ok=True)
        gaz = raw / "census" / "2024_Gaz_place_national.zip"
        if opts["download"]:
            self._fetch(GAZETTEER_URL, gaz)
            for spider in pipeline.SPIDERS:
                self._fetch(pipeline.ATP_URL.format(run=pipeline.ATP_RUN, spider=spider),
                            raw / "atp" / f"{spider}.geojson")
        if not gaz.exists():
            raise CommandError("Gazetteer missing; run with --download")

        n = pipeline.build_places(gaz, geo.places_path())
        geo.load_all_places.cache_clear()
        geo.load_places.cache_clear()
        geo._place_grid.cache_clear()
        self.stdout.write(f"us_places.csv: {n} place rows")

        stations, profile = pipeline.load_fuel_csv(opts["csv"])
        features = pipeline.load_atp_features(raw / "atp")
        matcher = pipeline.Matcher(features)
        matches = [matcher.match(s) for s in stations.values()]
        pipeline.write_geocodes(matches, settings.DATA_DIR / "station_geocodes.csv")

        us = [m for m in matches if m.method != "excluded_non_us"]
        conf = Counter(m.confidence for m in us)
        report = {
            "csv_profile": profile,
            "atp_run": pipeline.ATP_RUN,
            "atp_features_loaded": {k: len(v) for k, v in features.items()},
            "us_stations": len(us),
            "located_high": conf["high"],
            "located_medium": conf["medium"],
            "unlocated": conf["none"],
            "methods": dict(Counter(m.method for m in matches).most_common()),
            "located_by_brand": dict(Counter(m.brand for m in us if m.confidence != "none").most_common()),
            "located_by_state": dict(sorted(Counter(stations[m.opis_id].state for m in us
                                                    if m.confidence != "none").items())),
            "us_stations_by_state": dict(sorted(Counter(stations[m.opis_id].state for m in us).items())),
        }
        (settings.DATA_DIR / "geodata_report.json").write_text(json.dumps(report, indent=2))
        self.stdout.write(json.dumps({k: report[k] for k in
                                      ("csv_profile", "us_stations", "located_high", "located_medium",
                                       "unlocated", "methods")}, indent=2))

    def _fetch(self, url, dest):
        if dest.exists() and dest.stat().st_size > 0:
            return
        self.stdout.write(f"downloading {url}")
        for attempt in range(3):
            try:
                r = requests.get(url, timeout=300, headers={"User-Agent": settings.ROUTING["USER_AGENT"]})
                r.raise_for_status()
                dest.write_bytes(r.content)
                return
            except requests.RequestException as e:
                self.stderr.write(f"  attempt {attempt + 1} failed: {e}")
                time.sleep(2 ** attempt)
        raise CommandError(f"could not download {url}")
