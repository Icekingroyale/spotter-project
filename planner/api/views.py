"""HTTP endpoints for route plans and fuel station data."""

from django.db.models import Count, Q
from django.urls import reverse
from rest_framework.response import Response
from rest_framework.views import APIView

from planner.map_plans import save_map_plan
from planner.services.geometry import encode_polyline
from planner.services.planner import default_options, plan_trip
from stations.models import FuelStation

from .serializers import FuelStationSerializer, RoutePlanRequestSerializer


class RoutePlanView(APIView):
    """POST (JSON body) or GET (query string) a start/finish pair; returns route + fuel plan."""

    def get(self, request):
        return self._handle(request, request.query_params.dict())

    def post(self, request):
        return self._handle(request, request.data)

    def _handle(self, request, payload):
        ser = RoutePlanRequestSerializer(data=payload)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        opts = default_options(corridor_miles=d.get("corridor_miles"),
                               min_confidence=d.get("min_confidence"),
                               stop_penalty_usd=d.get("stop_penalty_usd"))
        result = plan_trip(d["start"], d["finish"], opts)
        plan_id = save_map_plan(result)
        route = result["route"].copy()
        if d["geometry"] == "polyline":
            coordinates = route.pop("geometry")["coordinates"]
            route["geometry_polyline6"] = encode_polyline([(lat, lon) for lon, lat in coordinates], 6)
        elif d["geometry"] == "none":
            route.pop("geometry")
            route.pop("geometry_points")
        map_url = request.build_absolute_uri(reverse("saved-map", kwargs={"plan_id": plan_id}))
        return Response({**result, "route": route, "map_url": map_url})


class StationListView(APIView):
    """GET /api/v1/stations/?state=TX&located=true&limit=100"""

    def get(self, request):
        qs = FuelStation.objects.all()
        state = request.query_params.get("state")
        if state:
            qs = qs.filter(state=state.upper())
        located = request.query_params.get("located")
        if located in ("true", "1"):
            qs = qs.exclude(location_confidence="none")
        elif located in ("false", "0"):
            qs = qs.filter(location_confidence="none")
        try:
            limit = max(1, min(500, int(request.query_params.get("limit", 100))))
        except ValueError:
            limit = 100
        total = qs.count()
        return Response({"count": total, "limit": limit,
                         "results": FuelStationSerializer(qs.order_by("opis_id")[:limit], many=True).data})


class HealthView(APIView):
    """Liveness + data coverage summary."""

    def get(self, request):
        agg = FuelStation.objects.aggregate(
            total=Count("id"),
            us=Count("id", filter=Q(country="US")),
            high=Count("id", filter=Q(location_confidence="high")),
            medium=Count("id", filter=Q(location_confidence="medium")),
        )
        return Response({
            "status": "ok" if agg["high"] else "degraded: run import_stations",
            "stations": {
                "unique_in_csv": agg["total"],
                "us": agg["us"],
                "located_high_confidence": agg["high"],
                "located_medium_confidence": agg["medium"],
                "unlocated_excluded": agg["us"] - agg["high"] - agg["medium"],
            },
        })
