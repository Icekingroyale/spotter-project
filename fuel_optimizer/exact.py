"""Exact minimum-cost refuelling plan ("fill-or-not" dynamic programme).

Based on the structural lemma of Khuller, Malekian & Mestre, *To fill or not to
fill: the gas station problem* (ESA 2007 / ACM TALG 2011):

    There is an optimal plan in which, at every stop ``u`` followed by stop ``v``,
      * if price(v) <= price(u): buy just enough at ``u`` to reach ``v`` on reserve;
      * if price(v) >  price(u): fill the tank at ``u``.

Consequently the fuel on arrival at a stop ``v`` can only take values in
``GV(v) = {0} U {U - w(x, v) : x before v, price(x) < price(v), w(x, v) <= U}``
(``U`` = usable range above reserve, ``w`` = leg length including detours), so
the continuous fuel dimension collapses to O(k) states per station, where ``k``
is the number of stations within one tank of range.

Modelling choices
-----------------
* The origin is a pseudo-station with price 0: "filling up" there is free and
  represents the full starting tank.
* The destination is a terminal with price 0 (cheaper than everything), so the
  plan arrives exactly on reserve and buys no fuel it does not need.
* Stations where nothing is bought are never stops: with detours, passing a
  station is free but stopping costs ``2 * detour``; the triangle inequality on
  ``w`` makes "stop and buy nothing" weakly dominated.

Complexity
----------
For each station ``u`` the two transition families reduce to
  * cheaper successors: ``cost = price_u * (w(u,v) - g) + C(v, 0)``, needing
    ``w(u,v) >= g``  -> one sort + suffix minimum, then binary search per ``g``;
  * dearer successors:  ``cost = price_u * (U - g) + C(v, U - w(u,v))`` -> the
    minimum over ``v`` is independent of ``g``.
Total time O(n * k * log k), memory O(n * k).
"""

from __future__ import annotations

import bisect
import math

from .model import InfeasibleRoute, Plan, Station, Stop, Vehicle

# Tiny per-stop penalty (USD) used only to break exact cost ties in favour of
# fewer stops. It is far below any reported precision and is not included in
# the reported plan cost.
STOP_TIEBREAK = 1e-9

_ZERO = -1  # key for the "arrive on reserve" fuel state


def solve(stations: list[Station], route_miles: float, vehicle: Vehicle | None = None,
          stop_penalty: float = 0.0) -> Plan:
    """Return the minimum-cost plan.

    ``stop_penalty`` (USD, default 0) adds a fixed cost per stop to the objective,
    trading a little fuel money for fewer stops. It does not affect the lemma (for
    a fixed stop sequence it is a constant), so the DP stays exact. The reported
    ``Plan.cost`` is always fuel money only.
    """
    vehicle = vehicle or Vehicle()
    if stop_penalty < 0:
        raise ValueError("stop_penalty must be >= 0")
    U = vehicle.usable_range_miles
    n = len(stations)
    st = sorted(stations, key=lambda s: (s.position, s.detour, s.price, s.id))

    # Node arrays: 0 = origin, 1..n = stations, n+1 = destination.
    pos = [0.0] + [s.position for s in st] + [route_miles]
    det = [0.0] + [s.detour for s in st] + [0.0]
    # price per mile of range; origin free; destination flagged as cheapest of all
    ppm = [0.0] + [s.price / vehicle.mpg for s in st] + [-1.0]
    dest = n + 1

    def w(u: int, v: int) -> float:
        return pos[v] - pos[u] + det[u] + det[v]

    # successor window: v > u with pos[v] - pos[u] <= U (w >= that difference)
    hi = [0] * (n + 2)
    j = 0
    for u in range(n + 2):
        if j < u + 1:
            j = u + 1
        while j <= dest and pos[j] - pos[u] <= U + 1e-9:
            j += 1
        hi[u] = j  # exclusive

    INF = math.inf
    # C[v][key] = min cost from node v (arriving with fuel defined by key) to the end.
    #   key == _ZERO -> arrival fuel 0;  key == x -> arrival fuel U - w(x, v)
    C: list[dict[int, float]] = [dict() for _ in range(n + 2)]
    choice: list[dict[int, tuple[int, int]]] = [dict() for _ in range(n + 2)]
    C[dest][_ZERO] = 0.0

    # arrival states of each node (computed from predecessors, independent of C)
    arrivals: list[list[int]] = [[_ZERO] for _ in range(n + 2)]
    for x in range(0, n + 1):
        for v in range(x + 1, min(hi[x], dest)):
            if ppm[x] < ppm[v] and w(x, v) <= U + 1e-9:
                arrivals[v].append(x)

    for u in range(n, -1, -1):
        cheaper_w: list[float] = []
        cheaper_val: list[float] = []
        cheaper_v: list[int] = []
        best_dear, best_dear_v = INF, -1
        for v in range(u + 1, hi[u]):
            wv = w(u, v)
            if wv > U + 1e-9:
                continue
            penalty = 0.0 if v == dest else stop_penalty + STOP_TIEBREAK
            if ppm[v] <= ppm[u]:
                cv = C[v].get(_ZERO, INF)
                if cv < INF:
                    cheaper_w.append(wv)
                    cheaper_val.append(ppm[u] * wv + cv + penalty)
                    cheaper_v.append(v)
            else:
                cv = C[v].get(u, INF)
                if cv + penalty < best_dear:
                    best_dear, best_dear_v = cv + penalty, v

        # sort cheaper successors by leg length and build suffix minima
        order = sorted(range(len(cheaper_w)), key=cheaper_w.__getitem__)
        sw = [cheaper_w[i] for i in order]
        suf_val = [INF] * (len(order) + 1)
        suf_v = [-1] * (len(order) + 1)
        for i in range(len(order) - 1, -1, -1):
            k = order[i]
            if cheaper_val[k] < suf_val[i + 1]:
                suf_val[i], suf_v[i] = cheaper_val[k], cheaper_v[k]
            else:
                suf_val[i], suf_v[i] = suf_val[i + 1], suf_v[i + 1]

        for key in arrivals[u]:
            g = 0.0 if key == _ZERO else U - w(key, u)
            best, pick = INF, None
            i = bisect.bisect_left(sw, g - 1e-9)
            if suf_val[i] < INF:
                best, pick = suf_val[i] - ppm[u] * g, (suf_v[i], 1)
            if best_dear < INF:
                c2 = ppm[u] * (U - g) + best_dear
                if c2 < best:
                    best, pick = c2, (best_dear_v, 2)
            if pick is not None:
                C[u][key] = best
                choice[u][key] = pick

    if _ZERO not in C[0]:
        raise _diagnose_infeasible(pos, det, hi, U, dest)

    # ---- reconstruct ----
    stops: list[Stop] = []
    u, key = 0, _ZERO
    fuel = 0.0  # origin pseudo-state: empty tank that "fills" for free
    while u != dest:
        v, kind = choice[u][key]
        g = fuel
        if kind == 1:
            buy = w(u, v) - g
            nxt_key = _ZERO
        else:
            buy = U - g
            nxt_key = u
        if u != 0:
            stops.append(Stop(station=st[u - 1], arrival_fuel_miles=g, purchase_miles=max(0.0, buy)))
        fuel = g + buy - w(u, v)
        if abs(fuel) < 1e-9:
            fuel = 0.0
        u, key = v, nxt_key

    plan = Plan(route_miles=route_miles, vehicle=vehicle, stops=stops, solver="exact_dp")
    plan.objective = C[0][_ZERO] - STOP_TIEBREAK * len(stops)
    return plan


def _diagnose_infeasible(pos, det, hi, U, dest) -> InfeasibleRoute:
    reach = [False] * (dest + 1)
    reach[0] = True
    for u in range(dest):
        if not reach[u]:
            continue
        for v in range(u + 1, hi[u]):
            if pos[v] - pos[u] + det[u] + det[v] <= U + 1e-9:
                reach[v] = True
    furthest = max(i for i in range(dest + 1) if reach[i])
    stuck = pos[furthest]
    nxt = next((pos[i] for i in range(furthest + 1, dest + 1) if pos[i] > stuck), pos[dest])
    return InfeasibleRoute(
        f"No reachable fuel station sequence: after route mile {stuck:.1f} the next "
        f"usable candidate is at mile {nxt:.1f}, beyond the {U:.0f}-mile usable range.",
        stuck_at_mile=stuck, next_station_mile=nxt,
    )
