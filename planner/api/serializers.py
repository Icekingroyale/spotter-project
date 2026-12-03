"""Validate route requests and serialize fuel station records."""

from rest_framework import serializers

from stations.models import FuelStation


class LocationField(serializers.Field):
    """Accepts "City, ST", "lat,lon", a free-text address, or {"lat": .., "lon": ..}."""

    default_error_messages = {
        "invalid": "Provide a string ('City, ST', 'lat,lon' or an address) or an object with lat and lon.",
        "blank": "This field may not be blank.",
        "too_long": "Location text is limited to 200 characters.",
    }

    def to_internal_value(self, data):
        if isinstance(data, dict):
            if "lat" not in data or "lon" not in data:
                self.fail("invalid")
            try:
                return {"lat": float(data["lat"]), "lon": float(data["lon"])}
            except (TypeError, ValueError):
                self.fail("invalid")
        if isinstance(data, str):
            text = data.strip()
            if not text:
                self.fail("blank")
            if len(text) > 200:
                self.fail("too_long")
            return text
        self.fail("invalid")

    def to_representation(self, value):
        return value


class RoutePlanRequestSerializer(serializers.Serializer):
    start = LocationField()
    finish = LocationField()
    corridor_miles = serializers.FloatField(required=False, min_value=0.5, max_value=15)
    min_confidence = serializers.ChoiceField(choices=["high", "medium"], required=False)
    stop_penalty_usd = serializers.FloatField(required=False, min_value=0, max_value=500)
    geometry = serializers.ChoiceField(choices=["geojson", "polyline", "none"], required=False,
                                       default="geojson")

    def validate(self, attrs):
        if attrs["start"] == attrs["finish"]:
            raise serializers.ValidationError({"finish": "Start and finish must differ."})
        return attrs


class FuelStationSerializer(serializers.ModelSerializer):
    class Meta:
        model = FuelStation
        fields = ["opis_id", "name", "address", "city", "state", "price", "price_min", "price_max",
                  "price_observations", "latitude", "longitude", "location_confidence",
                  "location_method", "location_source", "location_source_ref", "location_evidence"]
