"""Offline data pipeline: CSV profiling, Census places and station geolocation.

Nothing here runs during an API request. The management commands call these
functions once to produce two committed artefacts:

* ``data/us_places.csv``        – trimmed Census Gazetteer (place -> lat/lon)
* ``data/station_geocodes.csv`` – OPIS ID -> coordinates *with provenance*

Geolocation strategy (no invented coordinates)
----------------------------------------------
The CSV addresses are highway descriptors ("I-44, EXIT 283 & US-69"), which
street geocoders cannot resolve; a city-level geocode would put a truck stop at
a town centre that may be miles from the highway. Instead each station is
matched against brand store-locator data published by the All the Places
project (https://www.alltheplaces.xyz, CC0), which carries the operator's own
coordinates and, for most chains, the store number.

* ``high``   – brand + store number + state agree, AND the store lies within
               ``HIGH_MAX_CITY_MI`` of the Census location of the CSV city (or,
               if the city is not in the Gazetteer, the store's own city name
               matches).
* ``medium`` – no store number available/matching, but the brand has exactly one
               store in that city+state, it lies within ``MEDIUM_MAX_CITY_MI`` of
               the city, and no other store number contradicts the CSV.
* otherwise  – unlocated; excluded from planning (never placed at a city centre).
"""

from __future__ import annotations

import csv
import io
import json
import re
import statistics
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .geo import CANADIAN_PROVINCES, find_places, haversine_mi, norm_city

HIGH_MAX_CITY_MI = 25.0
LARGE_CITY_MAX_MI = 50.0   # store-number match whose own city name also matches the CSV city
MEDIUM_MAX_CITY_MI = 15.0

ATP_RUN = "2026-11-21-13-32-33"
ATP_URL = "https://alltheplaces-data.openaddresses.io/runs/{run}/output/{spider}.geojson"


# --------------------------------------------------------------------------
# Census Gazetteer -> data/us_places.csv
# --------------------------------------------------------------------------
_LSAD_SUFFIX = re.compile(
    r"\s+(city and borough|consolidated government|unified government|metropolitan government|"
    r"metro government|urban county|city|town|village|CDP|borough|municipality|plantation|"
    r"comunidad|zona urbana|corporation)$", re.I)
_LSAD_KIND = {"25": "city", "43": "town", "47": "village", "57": "CDP", "21": "borough",
              "55": "comunidad", "62": "zona urbana", "53": "municipality"}


def clean_place_name(raw: str) -> list[str]:
    """Return the canonical place name plus aliases (e.g. 'Nashville' for Nashville-Davidson)."""
    name = re.sub(r"\s*\(balance\)\s*$", "", raw.strip())
    prev = None
    while prev != name:
        prev, name = name, _LSAD_SUFFIX.sub("", name).strip()
    names = [name]
    # consolidated city-counties: "Nashville-Davidson metropolitan government (balance)",
    # "Louisville/Jefferson County metro government (balance)" -> also "Nashville", "Louisville"
    if re.search(r"government|\(balance\)", raw, re.I) and re.search(r"[-/]", name):
        names.append(re.split(r"[-/]", name)[0].strip())
    return names


def build_places(gazetteer_zip: Path, out_csv: Path) -> int:
    with zipfile.ZipFile(gazetteer_zip) as zf:
        member = next(n for n in zf.namelist() if n.endswith(".txt"))
        text = zf.read(member).decode("utf-8")
    rows = list(csv.reader(io.StringIO(text), delimiter="\t"))
    header = [h.strip() for h in rows[0]]
    idx = {h: i for i, h in enumerate(header)}
    out = []
    for r in rows[1:]:
        r = [c.strip() for c in r]
        for nm in clean_place_name(r[idx["NAME"]]):
            out.append({
                "state": r[idx["USPS"]], "name": nm,
                "lat": r[idx["INTPTLAT"]], "lon": r[idx["INTPTLONG"]],
                "kind": _LSAD_KIND.get(r[idx["LSAD"]], r[idx["LSAD"]]),
                "incorporated": "1" if r[idx["FUNCSTAT"]] == "A" else "0",
                "land_sqmi": r[idx["ALAND_SQMI"]],
            })
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    return len(out)


# --------------------------------------------------------------------------
# Supplied fuel CSV
# --------------------------------------------------------------------------
@dataclass
class CsvStation:
    opis_id: int
    names: list[str]
    address: str
    city: str
    state: str
    rack_id: int | None
    prices: list[float] = field(default_factory=list)

    @property
    def name(self) -> str:
        # the longest variant is usually the most descriptive ("PILOT TRAVEL CENTER #1243")
        return max(self.names, key=len)

    @property
    def country(self) -> str:
        return "CA" if self.state in CANADIAN_PROVINCES else "US"

    @property
    def price_mean(self) -> float:
        return statistics.fmean(self.prices)


def load_fuel_csv(path: Path) -> tuple[dict[int, CsvStation], dict]:
    """Aggregate rows by OPIS ID and return (stations, data-quality profile)."""
    stations: dict[int, CsvStation] = {}
    raw_rows, exact_dupes, seen_rows = 0, 0, set()
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            raw_rows += 1
            key = tuple(v.strip() for v in row.values())
            if key in seen_rows:
                exact_dupes += 1
            seen_rows.add(key)
            oid = int(row["OPIS Truckstop ID"])
            name = re.sub(r"\s+", " ", row["Truckstop Name"]).strip()
            st = stations.get(oid)
            if st is None:
                st = stations[oid] = CsvStation(
                    opis_id=oid, names=[], address=re.sub(r"\s+", " ", row["Address"]).strip(),
                    city=re.sub(r"\s+", " ", row["City"]).strip(), state=row["State"].strip().upper(),
                    rack_id=int(row["Rack ID"]) if row["Rack ID"].strip() else None)
            if name not in st.names:
                st.names.append(name)
            st.prices.append(float(row["Retail Price"]))
    multi = [s for s in stations.values() if len(s.prices) > 1]
    conflicting = [s for s in multi if max(s.prices) - min(s.prices) > 1e-9]
    profile = {
        "raw_rows": raw_rows,
        "exact_duplicate_rows": exact_dupes,
        "unique_opis_ids": len(stations),
        "ids_with_multiple_rows": len(multi),
        "ids_with_conflicting_prices": len(conflicting),
        "max_price_spread": round(max((max(s.prices) - min(s.prices) for s in multi), default=0), 4),
        "us_stations": sum(1 for s in stations.values() if s.country == "US"),
        "canadian_stations": sum(1 for s in stations.values() if s.country == "CA"),
        "price_min": round(min(min(s.prices) for s in stations.values()), 4),
        "price_max": round(max(max(s.prices) for s in stations.values()), 4),
    }
    return stations, profile


# --------------------------------------------------------------------------
# Brand rules and All the Places features
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class BrandRule:
    key: str
    pattern: str                       # regex on the CSV name (upper-case)
    spiders: tuple[str, ...]
    atp_brand: str | None = None       # regex on ATP brand/name to narrow multi-brand spiders
    # Do ATP refs use the same store numbering as the CSV?
    #   "same"    – a number match is strong evidence; a different number on the only
    #               nearby store is a contradiction (rejected)
    #   "partial" – numbers match for some sites only (e.g. legacy Petro numbering):
    #               a match is strong evidence, a mismatch is not a contradiction
    #   "none"    – refs are internal IDs; only the brand-unique-in-city rule applies
    numbering: str = "same"

    @property
    def store_numbers(self) -> bool:
        return self.numbering != "none"


TA_PETRO_NAME = r"^TA\b|TRAVEL ?CENTERS? OF AMERICA|\bPETRO STOPPING\b"
NUMBERED_PETRO_NAME = r"^PETRO\b(?![- ]?CARD|\s+(?:MART|PLAZA|USA|SERVE)\b).*#\s*\d+"

BRAND_RULES: tuple[BrandRule, ...] = (
    BrandRule("pilot_flying_j", r"\bPILOT\b|FLYING J|\bONE ?9\b", ("pilot_flying_j",)),
    BrandRule("loves", r"\bLOVE'?S\b", ("loves_us",)),
    BrandRule("petro_serve", r"\bPETRO SERVE\b", ("petro_serve_usa",)),
    BrandRule("ta_petro", f"{TA_PETRO_NAME}|{NUMBERED_PETRO_NAME}",
              ("travelcenters_of_america_us",), numbering="partial"),
    BrandRule("kwik_trip", r"KWIK (TRIP|STAR)", ("kwik_trip",)),
    BrandRule("maverik", r"MAVERIK", ("maverik",)),
    BrandRule("quiktrip", r"QUIKTRIP|^QT\b", ("quiktrip_us",), numbering="none"),
    BrandRule("speedway", r"SPEEDWAY", ("speedway_us", "seven_eleven_ca_us"), atp_brand=r"speedway",
              numbering="none"),
    BrandRule("stripes", r"STRIPES", ("seven_eleven_ca_us",), atp_brand=r"stripes|7-eleven"),
    BrandRule("seven_eleven", r"7\s?-?\s?ELEVEN", ("seven_eleven_ca_us",), atp_brand=r"7-eleven"),
    BrandRule("circle_k", r"CIRCLE K", ("circle_k",)),
    BrandRule("caseys", r"CASEY'?S", ("caseys_general_store_us",)),
    BrandRule("allsups_yesway", r"ALLSUP'?S|YESWAY", ("allsups_yesway_us",), numbering="none"),
    BrandRule("sheetz", r"SHEETZ", ("sheetz",)),
    BrandRule("road_ranger", r"ROAD RANGER", ("road_ranger_us",), numbering="none"),
    BrandRule("rutters", r"RUTTER'?S", ("rutters_us",)),
    BrandRule("thorntons", r"THORNTONS", ("thorntons_us",)),
    BrandRule("hucks", r"HUCK'?S", ("hucks_us",)),
    BrandRule("kwik_fill", r"KWIK FILL", ("kwik_fill_us",)),
    BrandRule("royal_farms", r"ROYAL FARMS", ("royal_farms",)),
    BrandRule("refuel", r"REFUEL|DOUBLE QUICK", ("refuel_double_quick_us",)),
    BrandRule("fast_stop", r"FAST STOP", ("fast_stop_us",)),
    BrandRule("mapco", r"MAPCO", ("mapco_us",)),
    BrandRule("bucees", r"BUC-?EE", ("bucees_us",)),
    BrandRule("wawa", r"\bWAWA\b", ("wawa",)),
    BrandRule("cumberland", r"CUMBERLAND FARMS", ("cumberland_farms_us",)),
    BrandRule("weigels", r"WEIGEL", ("weigels_us",)),
    BrandRule("stinker", r"STINKER", ("stinker_stores_us",)),
    BrandRule("ez_mart", r"E-?Z ?MART", ("ez_mart_us",)),
    BrandRule("family_express", r"FAMILY EXPRESS", ("family_express_us",)),
    BrandRule("duck_thru", r"DUCK THRU", ("duck_thru_us",)),
    BrandRule("rocket", r"\bROCKET\b", ("rocket_us",)),
    BrandRule("fastrac", r"FASTRAC", ("fastrac_cafe_us",)),
    BrandRule("hy_vee", r"HY-?VEE", ("hy_vee_us",)),
    BrandRule("irving", r"\bIRVING\b", ("irving_oil",)),
    BrandRule("ampm", r"\bAM ?PM\b", ("ampm_us",)),
    # Fuel brands whose ATP refs are internal IDs (not the CSV store numbers)
    BrandRule("cenex", r"\bCENEX\b", ("cenex",), numbering="none"),
    BrandRule("sinclair", r"SINCLAIR", ("sinclair_us",), numbering="none"),
    BrandRule("marathon", r"MARATHON", ("marathon_petroleum_us",), numbering="none"),
    BrandRule("chevron", r"CHEVRON|TEXACO", ("chevron_us",), numbering="none"),
    BrandRule("shell", r"\bSHELL\b", ("shell",), numbering="none"),
    BrandRule("bp", r"^BP\b|\bBP\b|AMOCO", ("bp",), numbering="none"),
    BrandRule("sunoco", r"SUNOCO", ("sunoco_us",), numbering="none"),
    BrandRule("valero", r"VALERO", ("valero",), numbering="none"),
    BrandRule("phillips", r"PHILLIPS 66|CONOCO|^76\b", ("phillips_66_conoco_76",), numbering="none"),
)

SPIDERS = sorted({s for r in BRAND_RULES for s in r.spiders})


@dataclass
class AtpFeature:
    spider: str
    ref: str
    store_number: int | None
    brand: str
    name: str
    city: str
    state: str
    lat: float
    lon: float

    @property
    def source_ref(self) -> str:
        return f"{self.spider}:{self.ref}"


def _store_number(ref: str) -> int | None:
    m = re.match(r"^0*(\d+)(?:[_-][A-Za-z]+)?$", (ref or "").strip())
    return int(m.group(1)) if m else None


def load_atp_features(raw_dir: Path) -> dict[str, list[AtpFeature]]:
    out: dict[str, list[AtpFeature]] = {}
    for spider in SPIDERS:
        path = raw_dir / f"{spider}.geojson"
        if not path.exists():
            continue
        feats = []
        seen = set()
        for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
            p, g = f.get("properties", {}), f.get("geometry") or {}
            if g.get("type") != "Point" or p.get("addr:country", "US") != "US":
                continue
            lon, lat = g["coordinates"][:2]
            ref = str(p.get("ref", ""))
            # some spiders emit one feature per amenity (e.g. "4464_fuel"/"4464_store")
            dedupe_key = (_store_number(ref) or ref, round(lat, 4), round(lon, 4))
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            feats.append(AtpFeature(
                spider=spider, ref=ref, store_number=_store_number(ref),
                brand=str(p.get("brand") or ""), name=str(p.get("name") or ""),
                city=str(p.get("addr:city") or ""), state=str(p.get("addr:state") or "").upper(),
                lat=float(lat), lon=float(lon)))
        out[spider] = feats
    return out


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------
@dataclass
class Match:
    opis_id: int
    confidence: str          # high / medium / none
    method: str
    brand: str = ""
    lat: float | None = None
    lon: float | None = None
    source: str = ""
    source_ref: str = ""
    evidence: str = ""


def csv_store_number(name: str) -> int | None:
    m = re.search(r"#\s*0*(\d+)", name)
    return int(m.group(1)) if m else None


def brand_for(name: str) -> BrandRule | None:
    up = name.upper()
    for rule in BRAND_RULES:
        if re.search(rule.pattern, up):
            return rule
    return None


class Matcher:
    def __init__(self, features: dict[str, list[AtpFeature]]):
        self.by_rule: dict[str, list[AtpFeature]] = {}
        for rule in BRAND_RULES:
            feats = [f for s in rule.spiders for f in features.get(s, [])]
            if rule.atp_brand:
                rx = re.compile(rule.atp_brand, re.I)
                feats = [f for f in feats if rx.search(f.brand) or rx.search(f.name)]
            # the same store can appear in two spiders (e.g. speedway_us and 7-Eleven's)
            uniq, seen = [], set()
            for f in feats:
                cell = (round(f.lat, 3), round(f.lon, 3))
                if cell in seen:
                    continue
                seen.add(cell)
                uniq.append(f)
            self.by_rule[rule.key] = uniq
        self.index_num: dict[str, dict[tuple[str, int], list[AtpFeature]]] = {}
        self.index_city: dict[str, dict[tuple[str, str], list[AtpFeature]]] = {}
        for key, feats in self.by_rule.items():
            num, city = defaultdict(list), defaultdict(list)
            for f in feats:
                if f.store_number is not None:
                    num[(f.state, f.store_number)].append(f)
                city[(f.state, norm_city(f.city))].append(f)
            self.index_num[key], self.index_city[key] = num, city

    def match(self, st: CsvStation) -> Match:
        if st.country != "US":
            return Match(st.opis_id, "none", "excluded_non_us")
        rule = None
        for nm in sorted(st.names, key=len, reverse=True):
            rule = brand_for(nm)
            if rule:
                break
        if rule is None:
            return Match(st.opis_id, "none", "no_brand_source")
        places = find_places(st.city, st.state)
        place = places[0] if places else None
        number = next((n for n in (csv_store_number(x) for x in st.names) if n is not None), None)

        def city_dist(f: AtpFeature) -> float | None:
            # several places can share a name within a state; use the closest one
            if not places:
                return None
            return min(haversine_mi(p.lat, p.lon, f.lat, f.lon) for p in places)

        def mk(conf, method, f: AtpFeature, evidence):
            return Match(st.opis_id, conf, method, rule.key, round(f.lat, 6), round(f.lon, 6),
                         f"alltheplaces:{f.spider}@{ATP_RUN}", f.source_ref, evidence)

        # 1) brand + store number + state, verified against the city location
        if rule.store_numbers and number is not None:
            cands = self.index_num[rule.key].get((st.state, number), [])
            for f in sorted(cands, key=lambda f: city_dist(f) if place else 0):
                d = city_dist(f)
                same_city = norm_city(f.city) == norm_city(st.city)
                if d is not None and d <= HIGH_MAX_CITY_MI:
                    return mk("high", "brand_store_number", f,
                              f"store #{number} in {st.state}; {d:.1f} mi from Census point of {st.city}")
                if same_city and (d is None or d <= LARGE_CITY_MAX_MI):
                    where = ("city not in Gazetteer" if d is None
                             else f"{d:.1f} mi from Census point (large city)")
                    return mk("high", "brand_store_number", f,
                              f"store #{number} in {st.state}; store city '{f.city}' matches ({where})")
            if cands:
                f = cands[0]
                d = city_dist(f)
                return Match(st.opis_id, "none", "store_number_location_conflict", rule.key,
                             evidence=f"store #{number} found in {f.city}, {f.state} "
                                      f"({'?' if d is None else f'{d:.0f}'} mi from {st.city}); rejected")

        # An ambiguous Petro name requires a corroborating store number.
        if rule.key == "ta_petro" and not any(re.search(TA_PETRO_NAME, name, re.I) for name in st.names):
            return Match(st.opis_id, "none", "brand_identity_unverified", rule.key)

        # 2) brand unique in city
        cands = self.index_city[rule.key].get((st.state, norm_city(st.city)), [])
        if place is not None:
            near = [f for f in self.by_rule[rule.key] if f.state == st.state
                    and city_dist(f) <= MEDIUM_MAX_CITY_MI]
            # stores listed under a different city name but inside the radius still count
            # towards ambiguity
            ids = {id(f) for f in cands}
            cands = cands + [f for f in near if id(f) not in ids]
        if len(cands) == 1:
            f = cands[0]
            d = city_dist(f)
            conflict = (rule.numbering == "same" and number is not None and f.store_number is not None
                        and f.store_number != number)
            if conflict:
                return Match(st.opis_id, "none", "store_number_conflict", rule.key,
                             evidence=f"only {rule.key} store near {st.city} is #{f.store_number}, CSV says #{number}")
            if d is not None and d > MEDIUM_MAX_CITY_MI:
                return Match(st.opis_id, "none", "brand_city_too_far", rule.key)
            if d is None and norm_city(f.city) != norm_city(st.city):
                return Match(st.opis_id, "none", "brand_city_unverified", rule.key)
            return mk("medium", "brand_unique_in_city", f,
                      f"only {rule.key} store in {st.city}, {st.state}"
                      + ("" if d is None else f"; {d:.1f} mi from Census point"))
        if len(cands) > 1:
            return Match(st.opis_id, "none", "brand_ambiguous_in_city", rule.key,
                         evidence=f"{len(cands)} {rule.key} stores near {st.city}, {st.state}")
        return Match(st.opis_id, "none", "brand_not_found", rule.key)


GEOCODE_FIELDS = ["opis_id", "confidence", "method", "brand", "lat", "lon", "source", "source_ref", "evidence"]


def write_geocodes(matches: list[Match], out_csv: Path) -> None:
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=GEOCODE_FIELDS)
        w.writeheader()
        for m in sorted(matches, key=lambda m: m.opis_id):
            w.writerow({k: ("" if getattr(m, k) is None else getattr(m, k)) for k in GEOCODE_FIELDS})


def read_geocodes(path: Path) -> dict[int, dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return {int(r["opis_id"]): r for r in csv.DictReader(fh)}
