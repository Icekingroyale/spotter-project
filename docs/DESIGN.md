# Design decisions

## Station identity

The price file has 6,626 US station IDs and contains no coordinates. A location match uses All The Places records derived from operator store locators. The bundled index has 2,214 high-confidence matches with consistent chains, store numbers, states, and a city check. Another 380 match a unique nearby store with clear brand identity. The planner uses high-confidence matches by default. A coverage gap returns a structured error with the last reachable mile.

The import groups price observations by OPIS ID and uses the mean for planning. The API includes the observed price range, observation count, match method, and source reference for each stop. Prices are a snapshot of the supplied file. [All The Places](https://www.alltheplaces.xyz/)

## Fuel model

The route is a line ordered by distance. Each candidate station has a projection onto that line and an estimated one-way access distance of 1.3 times its straight-line offset. The modeled leg between two stops includes progress along the main route, travel back from the first station, and travel to the second station.

The optimizer chooses both stops and purchase quantities. With a fixed pair of consecutive stops, a cheaper next station favors buying only enough to reach it. A more expensive next station favors filling at the current stop. This limits the fuel states the dynamic program needs to compare and lets it price the detour avoided by skipping a stop. The optimum applies to the route, matched candidates, prices, and estimated distances in that model. [Khuller, Malekian, and Mestre, *To Fill or Not to Fill*](https://doi.org/10.1145/1978782.1978791)

Before returning a plan, the service simulates the fuel ledger and checks that every modeled leg preserves the reserve, purchases stay within tank capacity, and stops progress along the route. Small cases are also tested against a reference solver that enumerates the stop subsets and solves the gallons purchased for each subset as a linear program.

## Routing and its limits

The service calls OSRM once on the usual path and can try Valhalla if the first provider is unavailable. City lookups and coordinate checks use local Census data. Free-form addresses can require a Nominatim call for each uncached endpoint. Routing responses are cached by endpoint coordinates. A saved map holds the exact plan for up to 24 hours in the cache, and the browser fetches the basemap separately. [OSRM](https://project-osrm.org/) · [Valhalla](https://valhalla.github.io/valhalla/) · [Census place data](https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html) · [State boundaries](https://www2.census.gov/geo/tiger/GENZ2025/kml/)

The map shows the provider's base route and pins for the proposed stops. The calculated fuel includes estimated detours. Access roads, truck restrictions, and border crossings along the returned route are outside the fuel model. Coverage is thinner in parts of the West. In a Seattle-to-Los Angeles check, the route was drivable and the available station matches could not bridge it on the modeled tank.

The first improvement would be a single waypoint request to verify the selected access roads, followed by recalculating fuel against the actual legs. That would address the largest uncertainty without paying for a routing request per candidate.
