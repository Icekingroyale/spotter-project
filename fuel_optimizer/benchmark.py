"""Benchmark the solvers on synthetic cross-country-sized corridors.

Run:  python -m fuel_optimizer.benchmark
"""

from __future__ import annotations

import random
import statistics
import time

from .baselines import discretized_dp, greedy
from .exact import solve
from .model import InfeasibleRoute, Station, Vehicle, validate_plan


def corridor(rng: random.Random, n: int, route: float) -> list[Station]:
    return [Station(id=f"s{i}", position=rng.uniform(0, route),
                    price=round(rng.uniform(2.9, 4.6), 3),
                    detour=0.0 if rng.random() < 0.5 else rng.uniform(0, 5))
            for i in range(n)]


def timed(fn, *args, repeat=3, **kw):
    best, result = float("inf"), None
    for _ in range(repeat):
        t0 = time.perf_counter()
        try:
            result = fn(*args, **kw)
        except InfeasibleRoute as e:
            result = e
        best = min(best, time.perf_counter() - t0)
    return best * 1000, result


def main():
    rng = random.Random(7)
    v = Vehicle()
    route = 2800.0
    print(f"route={route:.0f} mi, vehicle U={v.usable_range_miles:.0f} mi; times are best-of-3 (ms)")
    print(f"{'n':>5} {'exact_ms':>9} {'greedy_ms':>9} {'disc1mi_ms':>10} "
          f"{'exact_$':>9} {'greedy_$':>9} {'disc_$':>9}")
    for n in (50, 100, 200, 400, 800, 1600):
        stations = corridor(rng, n, route)
        te, pe = timed(solve, stations, route, v)
        tg, pg = timed(greedy, stations, route, v)
        if n <= 400:
            td, pd = timed(discretized_dp, stations, route, v, repeat=1)
        else:
            td, pd = float("nan"), None
        for p in (pe, pg, pd):
            if p is not None and not isinstance(p, Exception):
                validate_plan(p)
        fmt = lambda p: "infeas." if isinstance(p, Exception) else ("-" if p is None else f"{p.cost:9.2f}")
        print(f"{n:>5} {te:9.1f} {tg:9.1f} {td:10.1f} {fmt(pe):>9} {fmt(pg):>9} {fmt(pd):>9}")

    # Greedy regret distribution on many mid-size corridors
    regrets = []
    for _ in range(200):
        stations = corridor(rng, 120, route)
        try:
            pe = solve(stations, route, v)
            pg = greedy(stations, route, v)
        except InfeasibleRoute:
            continue
        regrets.append((pg.cost - pe.cost) / pe.cost * 100)
    worse = [r for r in regrets if r > 1e-9]
    print(f"\ngreedy vs exact over {len(regrets)} feasible 120-station corridors: "
          f"worse in {len(worse)} ({len(worse) / len(regrets):.0%}), "
          f"mean regret {statistics.mean(regrets):.2f}%, max {max(regrets):.2f}%")


if __name__ == "__main__":
    main()
