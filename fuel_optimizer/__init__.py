"""Standalone fuel-stop optimiser (no Django dependency).

Public API::

    from fuel_optimizer import Station, Vehicle, solve
    plan = solve(stations, route_miles=1200, vehicle=Vehicle())
"""

from .exact import solve
from .model import InfeasibleRoute, Plan, Station, Stop, Vehicle, leg_miles, validate_plan

__all__ = ["solve", "InfeasibleRoute", "Plan", "Station", "Stop", "Vehicle", "leg_miles", "validate_plan"]
