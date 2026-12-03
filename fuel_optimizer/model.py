"""Problem model shared by every solver in this package.

The package is deliberately free of Django imports so the algorithm can be
prototyped, tested and benchmarked on its own (Phase 2 of the assignment) and
then reused unchanged by the Django service layer.

Units
-----
Fuel is tracked internally in *miles of range* rather than gallons. With a fixed
MPG this is an exact linear rescaling, and it keeps distance/fuel arithmetic in
one unit. Results are converted back to gallons for reporting.

Geometry model
--------------
Each candidate station is described by
  * ``position``  – distance along the route (miles from the origin) of the
                    point where the vehicle leaves the route, and
  * ``detour``    – one-way extra miles from that route point to the station.

Visiting station ``v`` right after station/origin ``u`` therefore costs
``w(u, v) = (position_v - position_u) + detour_u + detour_v`` miles of fuel.
Skipping a station saves its detour, which is why this is *not* the textbook
fixed-path problem where every station lies exactly on the road. ``w`` obeys the
triangle inequality (w(u,k) <= w(u,v) + w(v,k)), which the exact solver relies on.
"""

from __future__ import annotations

from dataclasses import dataclass, field


class InfeasibleRoute(Exception):
    """Raised when no sequence of stops can complete the trip within range limits."""

    def __init__(self, message: str, *, stuck_at_mile: float | None = None,
                 next_station_mile: float | None = None):
        super().__init__(message)
        self.stuck_at_mile = stuck_at_mile
        self.next_station_mile = next_station_mile


@dataclass(frozen=True)
class Vehicle:
    tank_gallons: float = 50.0
    mpg: float = 10.0
    reserve_miles: float = 25.0

    @property
    def max_range_miles(self) -> float:
        return self.tank_gallons * self.mpg

    @property
    def usable_range_miles(self) -> float:
        """Range that may be consumed between fills without dipping into the reserve."""
        return self.max_range_miles - self.reserve_miles

    def __post_init__(self):
        if self.tank_gallons <= 0 or self.mpg <= 0:
            raise ValueError("tank_gallons and mpg must be positive")
        if not 0 <= self.reserve_miles < self.max_range_miles:
            raise ValueError("reserve_miles must be in [0, max range)")


@dataclass(frozen=True)
class Station:
    id: str
    position: float          # miles along the route where the vehicle exits
    price: float             # USD per gallon
    detour: float = 0.0      # one-way extra miles from the route to the station

    def __post_init__(self):
        if self.price <= 0:
            raise ValueError(f"station {self.id}: price must be positive")
        if self.detour < 0:
            raise ValueError(f"station {self.id}: detour must be non-negative")


@dataclass
class Stop:
    station: Station
    arrival_fuel_miles: float
    purchase_miles: float

    @property
    def departure_fuel_miles(self) -> float:
        return self.arrival_fuel_miles + self.purchase_miles


@dataclass
class Plan:
    route_miles: float
    vehicle: Vehicle
    stops: list[Stop] = field(default_factory=list)
    solver: str = ""
    objective: float | None = None   # solver objective (fuel cost + any stop penalties)

    # ---- derived figures (all reported in gallons / USD) ----
    @property
    def purchased_gallons(self) -> float:
        return sum(s.purchase_miles for s in self.stops) / self.vehicle.mpg

    @property
    def cost(self) -> float:
        return sum(s.purchase_miles / self.vehicle.mpg * s.station.price for s in self.stops)

    @property
    def detour_miles(self) -> float:
        return sum(2 * s.station.detour for s in self.stops)

    @property
    def driven_miles(self) -> float:
        return self.route_miles + self.detour_miles

    @property
    def consumed_gallons(self) -> float:
        return self.driven_miles / self.vehicle.mpg

    @property
    def end_fuel_gallons(self) -> float:
        return self.vehicle.tank_gallons + self.purchased_gallons - self.consumed_gallons


def leg_miles(a: Station | None, b: Station | None, route_miles: float) -> float:
    """Fuel (miles) needed to go from stop ``a`` to stop ``b``.

    ``None`` stands for the origin (when ``a`` is None) or the destination
    (when ``b`` is None); both lie on the route and carry no detour.
    """
    pa, da = (0.0, 0.0) if a is None else (a.position, a.detour)
    pb, db = (route_miles, 0.0) if b is None else (b.position, b.detour)
    return (pb - pa) + da + db


def validate_plan(plan: Plan, *, tol: float = 1e-6) -> None:
    """Independently re-simulate a plan and assert every physical constraint.

    Used by tests and by the Django service as a final safety net: a solver bug
    must never reach an API response as a plan that runs the truck dry.
    """
    v = plan.vehicle
    usable = v.usable_range_miles
    fuel = usable  # fuel above the reserve, in miles; the trip starts full
    prev: Station | None = None
    last_pos = 0.0
    for stop in plan.stops:
        st = stop.station
        if st.position < last_pos - tol:
            raise AssertionError("stops are not in route order")
        fuel -= leg_miles(prev, st, plan.route_miles)
        if fuel < -tol:
            raise AssertionError(f"fuel below reserve on arrival at {st.id}: {fuel:.4f}")
        if abs(fuel - stop.arrival_fuel_miles) > 1e-4:
            raise AssertionError(f"arrival fuel mismatch at {st.id}")
        if stop.purchase_miles < -tol:
            raise AssertionError("negative purchase")
        fuel += stop.purchase_miles
        if fuel > usable + tol:
            raise AssertionError(f"tank overfilled at {st.id}")
        prev, last_pos = st, st.position
    fuel -= leg_miles(prev, None, plan.route_miles)
    if fuel < -tol:
        raise AssertionError(f"fuel below reserve at destination: {fuel:.4f}")
