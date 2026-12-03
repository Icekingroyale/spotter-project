"""Django settings for the local route-planner demo."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"


def env_bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).lower() in {"1", "true", "yes", "on"}


# Development fallback only; set DJANGO_SECRET_KEY in any shared deployment.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "stations",
    "planner",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# Cache routes and geocodes across server restarts.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": os.environ.get("DJANGO_CACHE_DIR", str(BASE_DIR / ".cache" / "django")),
        "TIMEOUT": 60 * 60 * 24 * 7,
        "OPTIONS": {"MAX_ENTRIES": 5000},
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer",
                                 "rest_framework.renderers.BrowsableAPIRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "UNAUTHENTICATED_USER": None,
    "EXCEPTION_HANDLER": "planner.api.errors.exception_handler",
}

FUEL_PLANNER = {
    "TANK_GALLONS": float(os.environ.get("FUEL_TANK_GALLONS", 50)),
    "MPG": float(os.environ.get("FUEL_MPG", 10)),
    "RESERVE_MILES": float(os.environ.get("FUEL_RESERVE_MILES", 25)),
    # Stations farther than this (straight line) from the route polyline are ignored.
    "CORRIDOR_MILES": float(os.environ.get("FUEL_CORRIDOR_MILES", 5)),
    # Straight-line offset -> estimated road detour (one way) multiplier.
    "DETOUR_ROAD_FACTOR": float(os.environ.get("FUEL_DETOUR_ROAD_FACTOR", 1.3)),
    # Minimum location confidence used for planning: "high" or "medium".
    "MIN_LOCATION_CONFIDENCE": os.environ.get("FUEL_MIN_LOCATION_CONFIDENCE", "high"),
}

ROUTING = {
    # Comma-separated provider order; later providers are fallbacks on failure.
    "PROVIDERS": os.environ.get("ROUTING_PROVIDERS", "osrm,valhalla").split(","),
    "OSRM_URL": os.environ.get("OSRM_URL", "https://router.project-osrm.org"),
    "VALHALLA_URL": os.environ.get("VALHALLA_URL", "https://valhalla1.openstreetmap.de"),
    "TIMEOUT_SECONDS": float(os.environ.get("ROUTING_TIMEOUT_SECONDS", 25)),
    "USER_AGENT": os.environ.get("HTTP_USER_AGENT", "fuel-route-planner/1.0 (assessment demo)"),
}

GEOCODING = {
    # Free-text addresses that are not "City, ST" or coordinates fall back to Nominatim.
    "NOMINATIM_ENABLED": env_bool("NOMINATIM_ENABLED", True),
    "NOMINATIM_URL": os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org"),
}

# The browser fetches map tiles independently of the routing API.
MAP_TILES = {
    "URL": os.environ.get(
        "MAP_TILE_URL",
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"),
    "ATTRIBUTION": os.environ.get(
        "MAP_TILE_ATTRIBUTION",
        "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, USGS, NGA, EPA, USDA, NPS"),
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"planner": {"handlers": ["console"], "level": os.environ.get("PLANNER_LOG_LEVEL", "INFO")}},
}
