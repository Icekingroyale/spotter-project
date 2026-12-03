"""Alternative solvers kept for comparison (see docs/ALGORITHM_ANALYSIS.md).

* ``greedy`` – the classic "look ahead for the next cheaper station" heuristic.
  Optimal when every station lies on the road (no detours), but not with
  detours, because it decides stop-by-stop and cannot weigh the detour of a stop
  against stops further ahead. O(n * k).

* ``discretized_dp`` – forward DP over (station, fuel level) with fuel rounded
  to a fixed step. Simple and general (would also handle non-linear pricing),
  but approximate: arrival fuel is rounded *down* so plans stay feasible, which
  makes it slightly pessimistic, and it costs O(n * k * F) for F fuel levels.
"""

from __future__ import annotations

import math

from .model import InfeasibleRoute, Plan, Station, Stop, Vehicle, leg_miles


def greedy(stations: list[Station], route_miles: float, vehicle: Vehicle | None = None) -> Plan:
    vehicle = vehicle or Vehicle()
    U = vehicle.usable_range_miles
    st = sorted(stations, key=lambda s: (s.position, s.detour, s.price, s.id))
    stops: list[Stop] = []
    cur: Station | None = None          # None = origin
    cur_idx = -1
    fuel = U                            # start full (above reserve)

    while True:
        if leg_miles(cur, None, route_miles) <= fuel + 1e-9:
            return Plan(route_miles, vehicle, stops, solver="greedy")
        ahead = [(i, s) for i, s in enumerate(st) if i > cur_idx
                 and leg_miles(cur, s, route_miles) <= U + 1e-9]
        if cur is None:
            # At the origin the tank is already full: drive to a reachable stop.
            ahead = [(i, s) for i, s in ahead if leg_miles(None, s, route_miles) <= fuel + 1e-9]
        cur_price = 0.0 if cur is None else cur.price
        cheaper = next(((i, s) for i, s in ahead if s.price < cur_price), None)
        if cheaper is not None:
            i, nxt = cheaper
            need = leg_miles(cur, nxt, route_miles)
            buy = max(0.0, need - fuel)
        else:
            dest_leg = leg_miles(cur, None, route_miles)
            if cur is not None and dest_leg <= U + 1e-9:
                buy = max(0.0, dest_leg - fuel)
                stops.append(Stop(cur, fuel, buy))
                return Plan(route_miles, vehicle, stops, solver="greedy")
            if not ahead:
                raise InfeasibleRoute("greedy: no reachable station ahead",
                                      stuck_at_mile=0.0 if cur is None else cur.position)
            # fill up, then head for the cheapest reachable station (furthest on ties)
            buy = U - fuel if cur is not None else 0.0
            i, nxt = min(ahead, key=lambda t: (t[1].price, -t[1].position))
            need = leg_miles(cur, nxt, route_miles)
        if cur is not None:
            stops.append(Stop(cur, fuel, buy))
        fuel = fuel + buy - need
        cur, cur_idx = nxt, i


def discretized_dp(stations: list[Station], route_miles: float, vehicle: Vehicle | None = None,
                   step_miles: float = 1.0) -> Plan:
    vehicle = vehicle or Vehicle()
    U = vehicle.usable_range_miles
    F = int(math.floor(U / step_miles + 1e-9))   # fuel levels 0..F (in steps)
    st = sorted(stations, key=lambda s: (s.position, s.detour, s.price, s.id))
    nodes: list[Station | None] = [None] + st     # index 0 = origin
    n = len(nodes)
    INF = math.inf
    # best[i][f]: min cost to stand at node i with f steps of fuel (after arrival)
    best = [[INF] * (F + 1) for _ in range(n)]
    back: list[list[tuple[int, int, int] | None]] = [[None] * (F + 1) for _ in range(n)]
    best[0][F] = 0.0
    final_cost, final_state = INF, None

    for i in range(n):
        node = nodes[i]
        ppm_step = 0.0 if node is None else node.price / vehicle.mpg * step_miles
        # dep[f2] = min over f <= f2 of best[i][f] + price*(f2 - f)  (prefix scan)
        dep = [INF] * (F + 1)
        dep_from = [-1] * (F + 1)
        run, run_f = INF, -1
        for f2 in range(F + 1):
            if run < INF:
                run += ppm_step
            if best[i][f2] < run:
                run, run_f = best[i][f2], f2
            dep[f2], dep_from[f2] = run, run_f
        if node is None:  # origin: no purchases, tank is full
            dep = [INF] * F + [0.0]
            dep_from = [-1] * F + [F]
        # finish
        need = leg_miles(node, None, route_miles)
        need_steps = math.ceil(need / step_miles - 1e-9)
        if need_steps <= F and dep[need_steps] < final_cost:
            final_cost, final_state = dep[need_steps], (i, dep_from[need_steps], need_steps)
        for j in range(i + 1, n):
            leg = leg_miles(node, nodes[j], route_miles)
            if leg > U + 1e-9:
                if nodes[j].position - (0.0 if node is None else node.position) > U:
                    break
                continue
            leg_steps = leg / step_miles
            for f2 in range(math.ceil(leg_steps - 1e-9), F + 1):
                if dep[f2] == INF:
                    continue
                fa = int(math.floor(f2 - leg_steps + 1e-9))   # round arrival fuel down
                c = dep[f2] + (1e-9 if nodes[j] is not None else 0)
                if c < best[j][fa]:
                    best[j][fa] = c
                    back[j][fa] = (i, dep_from[f2], f2)

    if final_state is None:
        raise InfeasibleRoute("discretized_dp: destination unreachable")

    # reconstruct
    stops: list[Stop] = []
    i, f_arr, f_dep = final_state
    while i != 0:
        stops.append(Stop(nodes[i], f_arr * step_miles, (f_dep - f_arr) * step_miles))
        pi, pf_arr, pf_dep = back[i][f_arr]
        i, f_arr, f_dep = pi, pf_arr, pf_dep
    stops.reverse()
    # Re-express arrival fuel exactly (rounding only ever discarded fuel)
    fuel = U
    prev = None
    exact_stops = []
    for s in stops:
        fuel -= leg_miles(prev, s.station, route_miles)
        buy = min(s.purchase_miles, U - fuel)   # never overfill with the recovered fuel
        exact_stops.append(Stop(s.station, fuel, buy))
        fuel += buy
        prev = s.station
    return Plan(route_miles, vehicle, exact_stops, solver=f"discretized_dp(step={step_miles})")
