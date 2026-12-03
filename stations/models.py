"""Fuel station records with price observations and location provenance.

One row per *OPIS Truckstop ID*. The supplied CSV repeats some IDs with
different prices; the importer aggregates them (see ``price_*`` fields), and
coordinates come from the offline matching pipeline with explicit provenance.
"""

from django.db import models


class FuelStation(models.Model):
    class Confidence(models.TextChoices):
        HIGH = "high", "High: brand + store number + state + city distance agree"
        MEDIUM = "medium", "Medium: the only store of the brand in that city"
        NONE = "none", "Not located"

    opis_id = models.PositiveIntegerField(unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2, db_index=True)
    country = models.CharField(max_length=2, default="US")
    rack_id = models.PositiveIntegerField(null=True, blank=True)

    # Price used for planning (mean of the CSV observations for this ID) plus the
    # spread, so conflicting duplicates stay visible instead of silently dropped.
    price = models.DecimalField(max_digits=7, decimal_places=4)
    price_min = models.DecimalField(max_digits=7, decimal_places=4)
    price_max = models.DecimalField(max_digits=7, decimal_places=4)
    price_observations = models.PositiveSmallIntegerField(default=1)

    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    location_confidence = models.CharField(max_length=6, choices=Confidence.choices,
                                           default=Confidence.NONE, db_index=True)
    location_method = models.CharField(max_length=40, blank=True)
    location_source = models.CharField(max_length=120, blank=True)
    location_source_ref = models.CharField(max_length=200, blank=True)
    location_evidence = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["state", "city", "name"]
        indexes = [models.Index(fields=["location_confidence", "state"])]

    def __str__(self):
        return f"{self.name} ({self.city}, {self.state}) #{self.opis_id}"

    @property
    def is_located(self) -> bool:
        return self.latitude is not None and self.location_confidence != self.Confidence.NONE
