"""Root URL configuration for the API and map."""

from django.contrib import admin
from django.urls import include, path

from planner.urls import api_urlpatterns, page_urlpatterns

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_urlpatterns)),
    path("", include(page_urlpatterns)),
]
