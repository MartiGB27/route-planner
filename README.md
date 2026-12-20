# Route Planner

A data platform for planning flights between airports. It combines two public
APIs of different kinds:

- **[AirportMiles](https://airportmiles.com)**: airports, routes, distances,
  flight times and passenger traffic.
- **[AviationWeather.gov](https://aviationweather.gov)** (NOAA): observations
  (METAR), forecasts (TAF) and significant weather warnings (SIGMET).

Background ETLs store both in a MongoDB replica set. A REST API with JWT
authentication serves analytics that cross the two sources, for example a
route briefing that rates the weather at departure, at arrival and en route,
and proposes alternative airports when the destination is forecast severe.

## Quick start

Requirements: Docker with Docker Compose 2.24 or newer.

From a clean clone, one command starts everything:

```bash
git clone git@github.com:MartiGB27/route-planner.git
cd route-planner
docker compose up --build
```

Without a `.env` file the platform runs with development defaults, and the
first admin account is `admin@example.com` / `admin-dev-password`. To set your
own secrets and options, copy the template before starting:

```bash
cp .env.example .env
```

and set at least:

```bash
JWT_SECRET=...          # openssl rand -hex 32
ADMIN_EMAIL=admin@example.com
ADMIN_PASSWORD=...      # the first admin account, created at startup
```

- Web interface: http://localhost:8080 (log in with the admin account above)
- API and interactive documentation: http://localhost:8000/docs
- Health: http://localhost:8000/health

The ETLs start by themselves: airports after 5 seconds, then METAR, TAF and
SIGMET after about a minute. After two minutes the analytics have data.

## Architecture

```
            ┌──────────────── API (FastAPI) ─────────────────┐
 client ──▶ │ /auth /users   /analytics   /etl /admin /health │
            │        │             │            │             │
            │        │       reads only         ▼             │
            │        │             │     ETL runner + scheduler│
            └────────┼─────────────┼────────────┼─────────────┘
                     ▼             ▼            │  timeout, retries,
            ┌─────────────────────────────┐     │  circuit breaker
            │ MongoDB replica set (rs0)   │ ◀───┘
            │ mongo1 · mongo2 · mongo3    │     ▼
            └─────────────────────────────┘  airportmiles.com
                                             aviationweather.gov
```

| Part | Folder | Role |
|---|---|---|
| API clients | `api/app/clients/` | One call per URL allowed; timeout, retries with backoff, circuit breaker |
| ETL | `api/app/etl/` | Extract, transform, idempotent load; one run at a time per source; scheduler |
| Storage | `api/app/data/` | MongoDB (or in memory for tests); upsert by natural key |
| Auth and users | `api/app/auth/`, `api/app/users/` | JWT access + rotating refresh tokens, roles, soft delete |
| Analytics | `api/app/analytics/` | Risk engine and cross-source endpoints, with data freshness |
| Core | `api/app/core/` | Settings, JSON logs with request id, error format, usage statistics |
| Web interface | `frontend/` | React + TypeScript (Vite), charts with Recharts; served by nginx, which forwards `/api/` to the API |

## ETL sources

| Source | Calls | Default interval |
|---|---|---|
| `airports` | `/countries/spain.json`, `/airports/{iata}.json` per airport, `/routes/{o}-{d}.json` per route | 24 h |
| `metar` | `/metar?ids=...` (all airports in one call) | 30 min |
| `taf` | `/taf?ids=...` (all airports in one call) | 3 h |
| `sigmet` | `/sigmet?ids=LEBL` (global feed, filtered to LECB, LECM, GCCC) | 1 h |

Airports and routes are set in `.env` (`ETL_AIRPORTS`, `ETL_ROUTES`). Runs are
idempotent: running one twice stores nothing new.

## API

All endpoints are documented with examples at `/docs`. Errors share one
format: `{"error": {"status", "code", "message", "details", "request_id"}}`,
and every response has an `X-Request-ID` header.

| Endpoint | Access |
|---|---|
| `GET /health` | public |
| `POST /auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout` | public |
| `GET /users` | admin |
| `GET`, `PUT`, `DELETE /users/{id}` | owner or admin |
| `PUT /users/{id}/role` | admin |
| `POST /etl/{source}/run`, `GET /etl/{source}/results`, `/history` | admin |
| `GET /analytics/airports` | user |
| `GET /analytics/routes/{origin}/{dest}/briefing` | user |
| `GET /analytics/routes/{origin}/{dest}/alternatives` | user |
| `GET /analytics/countries/{code}/overview` | user |
| `GET /analytics/airports/ranking` | user |
| `GET /analytics/airports/{iata}/weather` | user |
| `GET /analytics/sigmets` | user |
| `GET /admin/usage`, `GET /admin/data/{kind}` | admin |

### Example calls

```bash
# Log in and keep the access token
TOKEN=$(curl -s -X POST http://localhost:8000/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email": "admin@example.com", "password": "..."}' | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')

# Route briefing Barcelona -> Madrid, departing now
curl -s http://localhost:8000/analytics/routes/BCN/MAD/briefing -H "Authorization: Bearer $TOKEN"

# Alternatives near Madrid, departing at 06:00 UTC
curl -s "http://localhost:8000/analytics/routes/BCN/MAD/alternatives?departure_at=2026-12-16T06:00:00Z" \
  -H "Authorization: Bearer $TOKEN"

# Run the METAR ETL by hand (admin) and see the result
curl -s -X POST http://localhost:8000/etl/metar/run -H "Authorization: Bearer $TOKEN"
curl -s http://localhost:8000/etl/metar/results -H "Authorization: Bearer $TOKEN"
```

`scripts/demo.sh` does the same with the admin account from `.env`:
`scripts/demo.sh briefing BCN MAD`, `scripts/demo.sh run metar`, ...

## Local development

```bash
docker compose up -d mongo1 mongo2 mongo3      # only the database
cd api
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:create_app --factory --reload
```

With `DATABASE_URL=mongodb://localhost:27017/?directConnection=true` in `.env`.
Set `ETL_ENABLED=false` while coding, so each reload does not call the sources;
run ETLs by hand from `/docs` instead. `python -m app.etl` runs every ETL once
against the real sources with in-memory storage.

### Web interface

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173, calls the API on :8000 through /api
```

Node 20 or newer. `npm run build` type-checks and builds the static files
that the Docker image serves.

| Page | For | Shows |
|---|---|---|
| Planner | users | Route briefing (origin at departure, destination at arrival, en route), decision, alternative airports |
| Insights | users | Conditions by airport size; passengers (AirportMiles) and time in bad weather (METAR) overlaid, with their correlation; weather time series; SIGMETs |
| ETL | admins | Run each source, follow the run, history |
| Monitor | admins | Health of the database, sources and circuit breakers; usage per endpoint and user |
| Users, Raw data | admins | Create, edit, change the role of and delete users; stored records as the ETL saved them |

## Tests

```bash
cd api
python -m pytest -q
# also against MongoDB:
MONGODB_TEST_URL="mongodb://localhost:27017/?directConnection=true" python -m pytest -q
```

The external APIs are mocked; `tests/fixtures/` holds real responses used to
detect changes in their format. GitHub Actions runs the tests (with MongoDB)
and builds the image on every push and pull request.

## Resilience and load

- Failure scenarios and the demo script: [`docs/failure-scenario.md`](docs/failure-scenario.md)
- Load test and results: [`loadtest/README.md`](loadtest/README.md)

## Security notes

- MongoDB runs without authentication inside the Docker network and is published
  only on `127.0.0.1:27017`, for local development. A real deployment would enable
  access control with a replica-set key file and not publish the port at all.
- The first admin comes from `ADMIN_EMAIL` / `ADMIN_PASSWORD` and is created only if
  that email has no account. Changing `ADMIN_PASSWORD` later does not change the
  stored password (the API logs a warning).

## Configuration

Every setting is an environment variable; `.env.example` lists them all with
comments. Secrets (`JWT_SECRET`, `ADMIN_PASSWORD`) live only in `.env`, which
is never committed.

## Data sources and attribution

- Airport, route and traffic data: [AirportMiles](https://airportmiles.com).
  Passenger figures are from Eurostat, as reported by AirportMiles.
- Weather data: [Aviation Weather Center](https://aviationweather.gov),
  NOAA / National Weather Service.

The weather risk levels of this project are a planning aid for a course
project, not operational aviation guidance.

## Team

Distributed Computing, Project 2 (2026-27), Universitat de Lleida.
