"""Exhaustive reference solver used only to verify the production algorithm.

It shares *no* logic with ``exact.py``: it does not use the fill-or-not lemma.
Instead it enumerates every subset of stations as the set of stops and, for
each subset, solves the purchase quantities as a linear programme with SciPy's
HiGHS solver:

    minimise   sum_i price_i * q_i
    subject to arrival fuel at every stop and at the destination >= 0
               departure fuel at every stop <= U
               q_i >= 0

Exponential (2^n LPs) and therefore limited to small synthetic instances, which
is exactly what an independent oracle should be. SciPy is a dev-only dependency.
"""

from __future__ import annotations

import itertools
import math

from .model import InfeasibleRoute, Plan, Station, Stop, Vehicle, leg_miles


def _solve_subset(chosen: list[Station], route_miles: float, U: float, mpg: float):
    from scipy.optimize import linprog

    k = len(chosen)
    legs = [leg_miles(None if i == 0 else chosen[i - 1], chosen[i] if i < k else None, route_miles)
            for i in range(k + 1)]
    if any(l > U + 1e-9 for l in legs):
        return None
    if k == 0:
        return (0.0, []) if legs[0] <= U + 1e-9 else None
    # fuel on arrival at stop j = U - sum(legs[:j+1]) + sum(q[:j])
    A, b = [], []
    for j in range(k + 1):                      # arrival >= 0 (stops and destination)
        A.append([-1.0 if i < j else 0.0 for i in range(k)])
        b.append(U - sum(legs[: j + 1]))
    for j in range(k):                          # departure <= U
        A.append([1.0 if i <= j else 0.0 for i in range(k)])
        b.append(sum(legs[: j + 1]))
    c = [s.price / mpg for s in chosen]
    res = linprog(c, A_ub=A, b_ub=b, bounds=[(0, None)] * k, method="highs")
    if res.status != 0:
        return None
    return float(res.fun), [float(x) for x in res.x]


def brute_force(stations: list[Station], route_miles: float, vehicle: Vehicle | None = None,
                max_stations: int = 14, stop_penalty: float = 0.0) -> Plan:
    vehicle = vehicle or Vehicle()
    if len(stations) > max_stations:
        raise ValueError("reference solver is exponential; keep instances small")
    U = vehicle.usable_range_miles
    st = sorted(stations, key=lambda s: (s.position, s.detour, s.price, s.id))
    best_cost, best = math.inf, None
    for r in range(len(st) + 1):
        for subset in itertools.combinations(st, r):
            sol = _solve_subset(list(subset), route_miles, U, vehicle.mpg)
            if sol is None:
                continue
            cost, q = sol
            cost += stop_penalty * r
            # prefer fewer stops on (numerical) ties, matching the production solver
            if cost < best_cost - 1e-7:
                best_cost, best = cost, (list(subset), q)
    if best is None:
        raise InfeasibleRoute("reference: no feasible subset")
    chosen, q = best
    stops, fuel, prev = [], U, None
    for s, qi in zip(chosen, q):
        fuel -= leg_miles(prev, s, route_miles)
        stops.append(Stop(s, fuel, qi))
        fuel += qi
        prev = s
    plan = Plan(route_miles, vehicle, stops, solver="reference_bruteforce_lp")
    plan.objective = best_cost
    return plan
