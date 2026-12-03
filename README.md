# Fuel Route Planner

A Django API for planning a driving route and fuel purchases between two locations in the contiguous United States. Each plan includes an interactive map.

## Run locally

Use Python 3.12 or newer. Setup uses the supplied price CSV and bundled location data. Live routes and map tiles need internet access.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py import_stations
python manage.py runserver
```

Open the [map](http://127.0.0.1:8000/) or import the [Postman collection](postman/fuel_route_planner.postman_collection.json). The following request can run from a second terminal.

```bash
curl -sS http://127.0.0.1:8000/api/v1/route-plan/ \
  -H 'Content-Type: application/json' \
  -d '{"start":"Chicago, IL","finish":"Denver, CO","geometry":"none"}'
```

Open `map_url` from the response to see the same plan. The example omits the route geometry from the JSON to keep it readable. The map link still includes the route.

## API

| Field | Meaning |
| --- | --- |
| `start`, `finish` | City and state, a coordinate pair, or an address. |
| `geometry` | `geojson` by default. Use `polyline` for precision-6 encoded geometry or `none` to omit it. |
| `corridor_miles` | Maximum straight-line distance from a candidate station to the route. Defaults to 5, with a range of 0.5 to 15. |
| `min_confidence` | `high` by default. Set `medium` to include medium-confidence matches. |
| `stop_penalty_usd` | Optional weight from 0 to 500 per stop. Defaults to 0. It influences selection. Reported fuel spend is the amount paid for fuel. |

The vehicle starts with 50 gallons and gets 10 MPG. The 25-mile reserve leaves 475 miles between fills. The API reports gallons consumed, gallons purchased, and spend on purchases separately. A short trip can use fuel from the starting tank and report zero spend.

The planner uses matched stations and estimated detours from a single driving route. Sparse coverage can produce a `422 no_feasible_fuel_plan`. Successful repeat requests for the same endpoints reuse the cached route. Opening the saved map makes zero routing calls.

## Verify

```bash
python -m pip install -r requirements-dev.txt
python manage.py check
python manage.py test
```

The tests run offline. See [design decisions and limitations](docs/DESIGN.md) for the fuel model, station identity rules, and sources.
