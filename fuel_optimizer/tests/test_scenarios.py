"""Hand-computed synthetic scenarios for the optimiser.

Vehicle: 50 gal tank, 10 MPG, 25-mile reserve -> usable range U = 475 miles.
Every expected figure below is worked out by hand in the comment next to it.
"""

import unittest

from fuel_optimizer import InfeasibleRoute, Station, Vehicle, solve, validate_plan
from fuel_optimizer.baselines import discretized_dp, greedy

V = Vehicle(tank_gallons=50, mpg=10, reserve_miles=25)


def S(id, pos, price, detour=0.0):
    return Station(id=id, position=pos, price=price, detour=detour)


class ScenarioTests(unittest.TestCase):
    def assertPlan(self, plan, stop_ids, cost, purchased_gal=None):
        validate_plan(plan)
        self.assertEqual([s.station.id for s in plan.stops], stop_ids)
        self.assertAlmostEqual(plan.cost, cost, places=6)
        if purchased_gal is not None:
            self.assertAlmostEqual(plan.purchased_gallons, purchased_gal, places=6)

    def test_no_stop_needed(self):
        # 475 miles uses exactly the usable range: arrive with the 2.5 gal reserve.
        plan = solve([S("A", 200, 2.0)], 475, V)
        self.assertPlan(plan, [], 0.0, 0.0)
        self.assertAlmostEqual(plan.end_fuel_gallons, 2.5)
        self.assertAlmostEqual(plan.consumed_gallons, 47.5)

    def test_one_required_stop(self):
        # arrive at mile 300 with 175 mi; need 300 mi -> buy 125 mi = 12.5 gal * $3 = $37.50
        plan = solve([S("A", 300, 3.0)], 600, V)
        self.assertPlan(plan, ["A"], 37.5, 12.5)
        self.assertAlmostEqual(plan.end_fuel_gallons, 2.5)

    def test_multiple_required_stops(self):
        # 1200 mi trip, 475 free from the start tank -> buy 725 mi = 72.5 gal * $3 = $217.50
        plan = solve([S("A", 400, 3.0), S("B", 800, 3.0)], 1200, V)
        self.assertPlan(plan, ["A", "B"], 217.5, 72.5)

    def test_cheaper_station_unreachable_from_origin(self):
        # X ($2.00, mile 480) is out of reach (480 > 475). Best: Z buys 5 mi ($1.75)
        # to reach X on reserve, then X buys 420 mi ($84.00) -> $85.75.
        # (Via Y instead would cost 0.5 gal * $4 + $84 = $86.00.)
        stations = [S("Y", 300, 4.0), S("Z", 470, 3.5), S("X", 480, 2.0)]
        plan = solve(stations, 900, V)
        self.assertPlan(plan, ["Z", "X"], 85.75)

    def test_cheapest_station_is_not_the_next_stop(self):
        # Same instance: the globally cheapest station (X) is not the first stop.
        plan = solve([S("Y", 300, 4.0), S("Z", 470, 3.5), S("X", 480, 2.0)], 900, V)
        self.assertNotEqual(plan.stops[0].station.id, "X")

    def test_partial_refuel_before_cheaper_station(self):
        # Origin -> B (500 mi) impossible. At A arrive with 75, buy 25 mi (2.5 gal * $3 = $7.50)
        # to reach B on reserve, then 400 mi (40 gal * $2.50 = $100) -> $107.50.
        plan = solve([S("A", 400, 3.0), S("B", 500, 2.5)], 900, V)
        self.assertPlan(plan, ["A", "B"], 107.5, 42.5)
        self.assertAlmostEqual(plan.stops[0].purchase_miles, 25.0)   # partial, not a fill-up

    def test_fill_up_at_cheap_station_before_dearer_one(self):
        # A ($2) at 400: arrive 75, fill to 475 (40 gal = $80); arrive at B (800) with 75,
        # buy 325 to finish at 1200 (32.5 gal * $4 = $130) -> $210.
        plan = solve([S("A", 400, 2.0), S("B", 800, 4.0)], 1200, V)
        self.assertPlan(plan, ["A", "B"], 210.0)
        self.assertAlmostEqual(plan.stops[0].purchase_miles, 400.0)

    def test_reserve_boundary(self):
        # Station exactly at the usable limit (475) is reachable, arriving on the reserve.
        plan = solve([S("A", 475, 3.0)], 950, V)
        self.assertPlan(plan, ["A"], 142.5, 47.5)
        self.assertAlmostEqual(plan.stops[0].arrival_fuel_miles, 0.0)
        self.assertAlmostEqual(plan.end_fuel_gallons, 2.5)
        # One mile further and the reserve would be violated -> infeasible.
        with self.assertRaises(InfeasibleRoute):
            solve([S("A", 476, 3.0)], 950, V)

    def test_infeasible_gap_reports_location(self):
        with self.assertRaises(InfeasibleRoute) as ctx:
            solve([S("A", 300, 3.0), S("B", 800, 3.0)], 1000, V)
        self.assertAlmostEqual(ctx.exception.stuck_at_mile, 300.0)
        self.assertAlmostEqual(ctx.exception.next_station_mile, 800.0)

    def test_no_stations_long_route(self):
        with self.assertRaises(InfeasibleRoute):
            solve([], 600, V)

    def test_detour_makes_cheaper_station_worse(self):
        # A on-route $3.00 vs B $2.90 with a 10-mile detour each way (20 extra miles).
        # A: buy 225 mi -> 22.5 gal * 3.00 = $67.50
        # B: arrive 475-360=115, need 360 -> 24.5 gal * 2.90 = $71.05
        plan = solve([S("A", 350, 3.0), S("B", 350, 2.9, detour=10)], 700, V)
        self.assertPlan(plan, ["A"], 67.5)

    def test_small_detour_still_worth_it(self):
        # With a 2-mile detour B wins: arrive 123, need 352 -> 22.9 gal * 2.90 = $66.41
        plan = solve([S("A", 350, 3.0), S("B", 350, 2.9, detour=2)], 700, V)
        self.assertPlan(plan, ["B"], 66.41)
        self.assertAlmostEqual(plan.detour_miles, 4.0)
        self.assertAlmostEqual(plan.consumed_gallons, 70.4)

    def test_greedy_is_suboptimal_with_detours(self):
        # 750-mile trip. Greedy heads for the cheapest reachable station B (detour 30 mi):
        #   arrive 475-430=45, need 350+30=380 -> buy 335 mi = 33.5 gal * 2.99 = $100.165
        # Exact uses on-route A: arrive 175, need 450 -> 27.5 gal * 3.00 = $82.50
        stations = [S("A", 300, 3.00), S("B", 400, 2.99, detour=30)]
        exact = solve(stations, 750, V)
        g = greedy(stations, 750, V)
        validate_plan(g)
        self.assertPlan(exact, ["A"], 82.5)
        self.assertEqual([s.station.id for s in g.stops], ["B"])
        self.assertAlmostEqual(g.cost, 100.165, places=6)

    def test_baselines_agree_on_simple_case(self):
        stations = [S("A", 400, 3.0), S("B", 500, 2.5)]
        for solver in (greedy, discretized_dp):
            plan = solver(stations, 900, V)
            validate_plan(plan)
            self.assertAlmostEqual(plan.cost, 107.5, places=6)

    def test_different_vehicle_parameters(self):
        # 20 gal * 25 mpg = 500 mi, reserve 0 -> U = 500; 800 mi trip, one stop at 400:
        # arrive 100, buy 300 mi = 12 gal * $4 = $48
        v = Vehicle(tank_gallons=20, mpg=25, reserve_miles=0)
        plan = solve([S("A", 400, 4.0)], 800, v)
        validate_plan(plan)
        self.assertAlmostEqual(plan.cost, 48.0)


if __name__ == "__main__":
    unittest.main()
