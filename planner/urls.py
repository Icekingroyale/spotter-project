from django.conf import settings
from django.urls import path
from django.views.generic import TemplateView

from .api.views import HealthView, RoutePlanView, StationListView
from .map_plans import load_map_plan

api_urlpatterns = [
    path("route-plan/", RoutePlanView.as_view(), name="route-plan"),
    path("stations/", StationListView.as_view(), name="stations"),
    path("health/", HealthView.as_view(), name="health"),
]

class MapView(TemplateView):
    template_name = "planner/map.html"

    def get_context_data(self, plan_id=None, **kwargs):
        saved_plan = load_map_plan(plan_id) if plan_id is not None else None
        return {**super().get_context_data(**kwargs), "tiles": settings.MAP_TILES,
                "saved_plan": saved_plan, "map_link_expired": plan_id is not None and saved_plan is None}


page_urlpatterns = [
    path("", MapView.as_view(), name="home"),
    path("map/", MapView.as_view(), name="map"),
    path("map/<uuid:plan_id>/", MapView.as_view(), name="saved-map"),
]
