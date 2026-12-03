"""Find stations near a driving route, optimize purchases, and validate the fuel ledger."""

from __future__ import annotations

import time
from dataclasses import dataclass

from django.conf import settings

from fuel_optimizer import InfeasibleRoute, Station, Vehicle, solve, validate_plan
from fuel_optimizer.baselines import greedy
from stations.services import located_stations

from . import geocoding
from .errors import NoFeasibleFuelPlan, StationDataMissing
from .geometry import LinearRoute, simplify
from .routing import CallLog, get_route

OPTIMALITY_NOTE = (
    "Minimum fuel spend for the modelled problem: the returned route, the located stations "
    "within the corridor, the CSV prices, and estimated detours (straight-line offset x road "
    "factor, both ways). Real detour distances, live prices and unlocated stations are not "
    "verified, so this is not a guarantee of real-world optimality."
)


FEWER_STOPS_PENALTY = 5.0


@dataclass
class PlanOptions:
    corridor_miles: float
    min_confidence: str
    stop_penalty_usd: float = 0.0    # optional fixed cost per stop (0 = pure fuel-cost minimum)


def default_options(**overrides) -> PlanOptions:
    cfg = settings.FUEL_PLANNER
    base = PlanOptions(corridor_miles=cfg["CORRIDOR_MILES"], min_confidence=cfg["MIN_LOCATION_CONFIDENCE"])
    for k, v in overrides.items():
        if v is not None:
            setattr(base, k, v)
    return base


def vehicle() -> Vehicle:
    cfg = settings.FUEL_PLANNER
    return Vehicle(tank_gallons=cfg["TANK_GALLONS"], mpg=cfg["MPG"], reserve_miles=cfg["RESERVE_MILES"])


def plan_trip(start, finish, options: PlanOptions) -> dict:
    t_all = time.perf_counter()
    timings: dict[str, float] = {}
    calls = CallLog()
    veh = vehicle()
    factor = settings.FUEL_PLANNER["DETOUR_ROAD_FACTOR"]

    t = time.perf_counter()
    a = geocoding.resolve(start, calls, "start")
    b = geocoding.resolve(finish, calls, "finish")
    timings["geocode_ms"] = _ms(t)

    t = time.perf_counter()
    route = get_route((a.lat, a.lon), (b.lat, b.lon), calls)
    timings["routing_ms"] = _ms(t)

    t = time.perf_counter()
    coords = route.coords
    line = LinearRoute(coords, provider_miles=route.distance_miles)
    pool = located_stations(options.min_confidence)
    if not pool:
        raise StationDataMissing("No geolocated stations are loaded. Run `python manage.py import_stations`.")
    lats = [c[0] for c in coords]
    lons = [c[1] for c in coords]
    min_lat, max_lat, min_lon, max_lon = min(lats), max(lats), min(lons), max(lons)
    pad = options.corridor_miles / 50.0 + 0.05
    pool = [s for s in pool if min_lat - pad <= s.lat <= max_lat + pad
            and min_lon - pad <= s.lon <= max_lon + pad]
    proj = line.project_points({s.opis_id: (s.lat, s.lon) for s in pool}, options.corridor_miles)
    by_id = {s.opis_id: s for s in pool}
    candidates = [Station(id=str(oid), position=p.route_mile, price=by_id[oid].price,
                          detour=p.offset_mi * factor) for oid, p in proj.items()]
    timings["corridor_ms"] = _ms(t)

    t = time.perf_counter()
    try:
        plan = solve(candidates, route.distance_miles, veh, stop_penalty=options.stop_penalty_usd)
    except InfeasibleRoute as e:
        stuck = e.stuck_at_mile or 0.0
        lat, lon = line.point_at(stuck)
        raise NoFeasibleFuelPlan(
            "No sequence of eligible fuel stations can complete this trip within the "
            f"{veh.usable_range_miles:.0f}-mile usable range (500-mile tank minus "
            f"{veh.reserve_miles:.0f}-mile reserve).",
            route_distance_miles=round(route.distance_miles, 1),
            stranded_after_route_mile=round(stuck, 1),
            stranded_near={"lat": round(lat, 5), "lon": round(lon, 5)},
            next_candidate_route_mile=round(e.next_station_mile, 1) if e.next_station_mile else None,
            corridor_stations_considered=len(candidates),
            hint="Coverage is limited to stations with matched locations. Try "
                 "corridor_miles up to 15 or min_confidence=medium.",
        )
    validate_plan(plan)          # independent physics check before anything is returned
    timings["optimize_ms"] = _ms(t)

    try:
        baseline = greedy(candidates, route.distance_miles, veh).cost
    except InfeasibleRoute:
        baseline = None

    # The pure cost minimum may make extra stops to save cents; show the trade-off.
    alternative = None
    if options.stop_penalty_usd < FEWER_STOPS_PENALTY and plan.stops:
        alt = solve(candidates, route.distance_miles, veh, stop_penalty=FEWER_STOPS_PENALTY)
        if len(alt.stops) < len(plan.stops):
            alternative = {
                "stop_penalty_usd": FEWER_STOPS_PENALTY,
                "number_of_stops": len(alt.stops),
                "total_fuel_cost_usd": round(sum(
                    round(s.purchase_miles / veh.mpg * s.station.price, 2) for s in alt.stops), 2),
                "stop_opis_ids": [int(s.station.id) for s in alt.stops],
                "how_to_request": f"repeat the request with stop_penalty_usd={FEWER_STOPS_PENALTY:g}",
            }

    stops = []
    for i, stop in enumerate(plan.stops, 1):
        s = by_id[int(stop.station.id)]
        p = proj[s.opis_id]
        gallons = stop.purchase_miles / veh.mpg
        stops.append({
            "sequence": i,
            "opis_id": s.opis_id,
            "name": s.name,
            "address": s.address,
            "city": s.city,
            "state": s.state,
            "location": {"lat": s.lat, "lon": s.lon},
            "route_mile": round(stop.station.position, 1),
            "off_route_miles": round(p.offset_mi, 2),
            "estimated_detour_miles_round_trip": round(2 * stop.station.detour, 2),
            "price_per_gallon": round(s.price, 4),
            "price_range_in_csv": [round(s.price_min, 4), round(s.price_max, 4)],
            "price_observations": s.price_observations,
            "fuel_on_arrival_gallons": round((stop.arrival_fuel_miles + veh.reserve_miles) / veh.mpg, 2),
            "gallons_purchased": round(gallons, 3),
            "cost_usd": round(gallons * s.price, 2),
            "fuel_on_departure_gallons": round((stop.departure_fuel_miles + veh.reserve_miles) / veh.mpg, 2),
            "fill_type": "full" if abs(stop.departure_fuel_miles - veh.usable_range_miles) < 1e-6 else "partial",
            "location_confidence": s.confidence,
            "location_method": s.method,
            "location_source": s.source,
            "location_source_ref": s.source_ref,
            "location_evidence": s.evidence,
        })

    total_cost = round(sum(x["cost_usd"] for x in stops), 2)
    cheapest = min((c.price for c in candidates), default=None)
    response = {
        "start": a.as_dict(),
        "finish": b.as_dict(),
        "route": {
            "provider": route.provider,
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_seconds / 3600, 2),
            "bbox": [round(min_lon, 5), round(min_lat, 5), round(max_lon, 5), round(max_lat, 5)],
        },
        "fuel_plan": {
            "total_fuel_cost_usd": total_cost,
            "fuel_purchased_gallons": round(plan.purchased_gallons, 3),
            "fuel_consumed_gallons": round(plan.consumed_gallons, 3),
            "starting_fuel_gallons": veh.tank_gallons,
            "ending_fuel_gallons": round(plan.end_fuel_gallons, 3),
            "number_of_stops": len(stops),
            "estimated_detour_miles": round(plan.detour_miles, 2),
            "total_miles_including_detours": round(plan.driven_miles, 1),
            "stops": stops,
        },
        "assumptions": {
            "tank_gallons": veh.tank_gallons,
            "mpg": veh.mpg,
            "max_range_miles": veh.max_range_miles,
            "reserve_miles": veh.reserve_miles,
            "starts_with_full_tank": True,
            "starting_fuel_is_prepaid": True,
            "total_fuel_cost_usd_counts": "only fuel purchased during the trip",
            "corridor_miles": options.corridor_miles,
            "detour_road_factor": factor,
            "min_location_confidence": options.min_confidence,
            "stop_penalty_usd": options.stop_penalty_usd,
            "price_rule": "mean of the CSV rows for the same OPIS ID (range reported per stop)",
        },
        "optimization": {
            "solver": "exact fill-or-not dynamic programme (fuel_optimizer.exact)",
            "optimality": OPTIMALITY_NOTE,
            "corridor_stations_considered": len(candidates),
            "cheapest_corridor_price": round(cheapest, 4) if cheapest else None,
            "greedy_baseline_cost_usd": None if baseline is None else round(baseline, 2),
            "fewer_stops_alternative": alternative,
        },
        "meta": {
            "external_calls": {"routing": calls.routing, "geocoding": calls.geocoding,
                               "total": calls.routing + calls.geocoding},
            "route_cache_hit": route.cached,
            "external_call_log": calls.events,
            "timings_ms": timings,
        },
    }
    simplified = simplify(coords, tolerance_mi=0.03)
    response["route"]["geometry"] = {"type": "LineString",
                                     "coordinates": [[round(lo, 6), round(la, 6)] for la, lo in simplified]}
    response["route"]["geometry_points"] = len(simplified)
    timings["total_ms"] = _ms(t_all)
    return response


def warmup() -> None:
    """Load the Census places and station snapshot before the first request."""
    from stations.geo import load_places, nearest_place
    load_places()
    nearest_place(39.0, -98.0)
    try:
        located_stations(default_options().min_confidence)
    except Exception:  # DB may not be migrated yet; the first request will report it
        pass


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)
