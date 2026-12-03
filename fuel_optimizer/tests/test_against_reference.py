"""Randomised differential test: exact DP vs an independent exhaustive LP oracle."""

import random
import unittest

from fuel_optimizer import InfeasibleRoute, Station, Vehicle, solve, validate_plan
from fuel_optimizer.baselines import discretized_dp, greedy

try:
    import scipy  # noqa: F401
    HAVE_SCIPY = True
except ImportError:  # pragma: no cover
    HAVE_SCIPY = False

V = Vehicle()


def random_instance(rng: random.Random, n: int):
    route = rng.uniform(500, 1700)
    stations = []
    for i in range(n):
        detour = 0.0 if rng.random() < 0.4 else rng.uniform(0, 20)
        stations.append(Station(id=f"s{i}", position=rng.uniform(0, route),
                                price=round(rng.uniform(2.6, 4.6), 3), detour=detour))
    return stations, route


@unittest.skipUnless(HAVE_SCIPY, "scipy needed for the reference solver")
class DifferentialTests(unittest.TestCase):
    TRIALS = 300

    def test_exact_matches_bruteforce_lp(self):
        from fuel_optimizer.reference import brute_force

        rng = random.Random(20261202)
        stats = {"feasible": 0, "infeasible": 0, "greedy_worse": 0, "max_greedy_gap": 0.0,
                 "max_disc_gap": 0.0}
        for trial in range(self.TRIALS):
            stations, route = random_instance(rng, rng.randint(1, 9))
            try:
                ref = brute_force(stations, route, V)
            except InfeasibleRoute:
                stats["infeasible"] += 1
                with self.assertRaises(InfeasibleRoute, msg=f"trial {trial}"):
                    solve(stations, route, V)
                continue
            stats["feasible"] += 1
            plan = solve(stations, route, V)
            validate_plan(plan)
            validate_plan(ref)
            self.assertAlmostEqual(plan.cost, ref.cost, places=5, msg=f"trial {trial}")

            g = greedy(stations, route, V)   # greedy may also fail where a plan exists
            validate_plan(g)
            self.assertGreaterEqual(g.cost, ref.cost - 1e-6)
            if g.cost > ref.cost + 1e-6:
                stats["greedy_worse"] += 1
                stats["max_greedy_gap"] = max(stats["max_greedy_gap"], g.cost - ref.cost)

            d = discretized_dp(stations, route, V, step_miles=1.0)
            validate_plan(d)
            self.assertGreaterEqual(d.cost, ref.cost - 1e-6)
            stats["max_disc_gap"] = max(stats["max_disc_gap"], d.cost - ref.cost)

        self.assertGreater(stats["feasible"], 100)
        self.assertGreater(stats["greedy_worse"], 0)
        self.assertGreater(stats["infeasible"], 5)
        print(f"\n[differential] {stats}")


    def test_exact_matches_bruteforce_with_stop_penalty(self):
        from fuel_optimizer.reference import brute_force

        rng = random.Random(99)
        checked = 0
        for trial in range(150):
            stations, route = random_instance(rng, rng.randint(1, 8))
            penalty = rng.choice([0.5, 5.0, 25.0])
            try:
                ref = brute_force(stations, route, V, stop_penalty=penalty)
            except InfeasibleRoute:
                continue
            plan = solve(stations, route, V, stop_penalty=penalty)
            validate_plan(plan)
            self.assertAlmostEqual(plan.objective, ref.objective, places=5, msg=f"trial {trial}")
            self.assertAlmostEqual(plan.cost + penalty * len(plan.stops), ref.objective, places=5)
            checked += 1
        self.assertGreater(checked, 50)


if __name__ == "__main__":
    unittest.main()
