"""Small geographic helpers shared by the data pipeline and the planner."""

from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings

EARTH_RADIUS_MI = 3958.7613
KM_PER_MI = 1.609344

CONTIGUOUS_STATES = {
    "AL", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "ID", "IL", "IN", "IA", "KS",
    "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM",
    "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA",
    "WA", "WV", "WI", "WY",
}
NON_CONTIGUOUS_STATES = {"AK", "HI", "PR", "VI", "GU", "AS", "MP"}
CANADIAN_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}

STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
    "PUERTO RICO": "PR",
}

def haversine_mi(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(min(1.0, math.sqrt(a)))


_ABBREV = [(r"^ST\.? ", "SAINT "), (r"^STE\.? ", "SAINTE "), (r"^FT\.? ", "FORT "),
           (r"^MT\.? ", "MOUNT "), (r"^PT\.? ", "PORT "), (r" ST\.? ", " SAINT ")]


def norm_city(name: str) -> str:
    """Normalise a city name for comparison ("St. Louis" == "SAINT LOUIS")."""
    s = (name or "").upper().strip()
    s = re.sub(r"\s+", " ", s)
    for pat, rep in _ABBREV:
        s = re.sub(pat, rep, s)
    # spaces are dropped too: the CSV writes "Mc Calla"/"Du Bois", the Census "McCalla"/"DuBois"
    return re.sub(r"[^A-Z0-9]", "", s)


def norm_state(value: str) -> str | None:
    s = (value or "").strip().upper().replace(".", "")
    if len(s) == 2:
        return s
    return STATE_NAMES.get(s)


@dataclass(frozen=True)
class Place:
    state: str
    name: str
    lat: float
    lon: float
    kind: str           # e.g. "city", "CDP", "town"
    incorporated: bool
    land_sqmi: float


def places_path() -> Path:
    return settings.DATA_DIR / "us_places.csv"


@lru_cache(maxsize=1)
def load_all_places() -> dict[tuple[str, str], list[Place]]:
    out: dict[tuple[str, str], list[Place]] = {}
    with open(places_path(), newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            p = Place(row["state"], row["name"], float(row["lat"]), float(row["lon"]),
                      row["kind"], row["incorporated"] == "1", float(row["land_sqmi"]))
            out.setdefault((p.state, norm_city(p.name)), []).append(p)
    for lst in out.values():
        lst.sort(key=lambda p: (p.incorporated, p.land_sqmi), reverse=True)
    return out


def find_places(city: str, state: str) -> list[Place]:
    """All Census places with this (normalised) name in the state, best first."""
    return load_all_places().get((state, norm_city(city)), [])


@lru_cache(maxsize=1)
def load_places() -> dict[tuple[str, str], Place]:
    """(state, normalised name) -> best Place, from the Census Gazetteer extract.

    When several places share a name within a state, prefer incorporated places
    over CDPs, then the larger land area.
    """
    return {k: v[0] for k, v in load_all_places().items()}


def find_place(city: str, state: str) -> Place | None:
    return load_places().get((state, norm_city(city)))


@lru_cache(maxsize=1)
def _place_grid() -> dict[tuple[int, int], list[Place]]:
    grid: dict[tuple[int, int], list[Place]] = {}
    for p in load_places().values():
        grid.setdefault((int(math.floor(p.lat)), int(math.floor(p.lon))), []).append(p)
    return grid


def nearest_place(lat: float, lon: float, max_mi: float = 75.0) -> tuple[Place | None, float]:
    grid = _place_grid()
    best, best_d = None, math.inf
    ci, cj = int(math.floor(lat)), int(math.floor(lon))
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for p in grid.get((ci + di, cj + dj), ()):
                d = haversine_mi(lat, lon, p.lat, p.lon)
                if d < best_d:
                    best, best_d = p, d
    if best_d > max_mi:
        return None, best_d
    return best, best_d
