"""Domain errors raised by the planner services and mapped to HTTP by the API layer."""


class PlannerError(Exception):
    status_code = 400
    code = "planner_error"

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.message = message
        self.details = details


class LocationNotFound(PlannerError):
    status_code = 422
    code = "location_not_found"


class UnsupportedLocation(PlannerError):
    status_code = 422
    code = "unsupported_location"


class RouteNotFound(PlannerError):
    status_code = 422
    code = "route_not_found"


class NoFeasibleFuelPlan(PlannerError):
    status_code = 422
    code = "no_feasible_fuel_plan"


class RoutingUnavailable(PlannerError):
    status_code = 503
    code = "routing_provider_unavailable"


class StationDataMissing(PlannerError):
    status_code = 503
    code = "station_data_missing"
