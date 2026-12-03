"""Load the supplied CSV + committed geocodes into the database.

    python manage.py import_stations

Rows are replaced in one transaction so the import can be safely repeated.
"""

from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from stations import pipeline
from stations.models import FuelStation
from stations.services import invalidate_station_index


class Command(BaseCommand):
    help = "Import station prices and matched coordinates into the database"

    def add_arguments(self, parser):
        parser.add_argument("--csv", default=str(settings.DATA_DIR / "fuel-prices-for-be-assessment.csv"))
        parser.add_argument("--geocodes", default=str(settings.DATA_DIR / "station_geocodes.csv"))

    def handle(self, *args, **opts):
        stations, profile = pipeline.load_fuel_csv(opts["csv"])
        geocodes = pipeline.read_geocodes(opts["geocodes"])
        q = Decimal("0.0001")
        objs = []
        for s in stations.values():
            g = geocodes.get(s.opis_id, {})
            located = g.get("confidence") in ("high", "medium") and g.get("lat")
            objs.append(FuelStation(
                opis_id=s.opis_id, name=s.name, address=s.address, city=s.city, state=s.state,
                country=s.country, rack_id=s.rack_id,
                price=Decimal(str(s.price_mean)).quantize(q),
                price_min=Decimal(str(min(s.prices))).quantize(q),
                price_max=Decimal(str(max(s.prices))).quantize(q),
                price_observations=len(s.prices),
                latitude=float(g["lat"]) if located else None,
                longitude=float(g["lon"]) if located else None,
                location_confidence=g.get("confidence", "none") if located else "none",
                location_method=g.get("method", ""),
                location_source=g.get("source", "") if located else "",
                location_source_ref=g.get("source_ref", "") if located else "",
                location_evidence=g.get("evidence", "")[:300],
            ))
        with transaction.atomic():
            FuelStation.objects.all().delete()
            FuelStation.objects.bulk_create(objs, batch_size=1000)
        invalidate_station_index()
        located = sum(1 for o in objs if o.latitude is not None)
        self.stdout.write(self.style.SUCCESS(
            f"Imported {len(objs)} stations from {profile['raw_rows']} CSV rows; "
            f"{located} with matched coordinates."))
