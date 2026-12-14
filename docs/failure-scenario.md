# Failure scenarios (N1)

The platform must keep serving its stored data when a dependency fails, and
say how old that data is. This document is the script for the demo. The same
behaviour is checked automatically in `api/tests/test_failures.py`.

All commands run from the repository root with the API started
(`cd api && uvicorn app.main:create_app --factory`) and MongoDB up
(`docker compose up -d`). `scripts/demo.sh` logs in with the admin account
from `.env` and prints the JSON answers.

## What resilience is built in

| Mechanism | Where | Effect |
|---|---|---|
| Timeout on every external call | `clients/base.py` (`HTTP_TIMEOUT_SECONDS`) | A slow source cannot block a run for long |
| Retries with exponential backoff, only for transient failures | `clients/base.py` (`HTTP_MAX_ATTEMPTS`, `HTTP_BACKOFF_BASE`) | Timeouts, connection errors, 5xx and 429 are retried; 404 and bad data are not |
| `Retry-After` honoured on 429 | `clients/base.py` | The source sets the pace when it asks to |
| A run never raises | `etl/base.py` | A failed source marks its run `failed`; the API and the other sources go on |
| Stop after 3 transient failures in a row | `etl/sources/airports_etl.py` | A source that is down costs seconds, not minutes |
| Analytics read only the database | `analytics/service.py` | Answers do not depend on the sources being up |
| `data_quality` in every analytics answer | `analytics/service.py` | Age of each piece of data, `stale` flag, missing data |
| `/health` per source | `health.py` | `ok`, `degraded` (recent data, last run failed), `down` (no recent data) |
| Circuit breaker per source | `clients/circuit.py` (`CIRCUIT_FAILURE_THRESHOLD`, `CIRCUIT_RESET_SECONDS`) | After repeated failures a source is paused; calls fail at once until one trial call succeeds |
| Database errors give 503 | `core/errors.py` | A clear, retryable answer instead of a 500 |
| Interrupted runs closed at startup | `main.py`, `fail_interrupted_runs` | A crash mid-run does not block that source forever |
| Replica set of three MongoDB nodes | `docker-compose.yml` | Losing one node keeps the data available |

## Scenario 1: a weather source goes down

**Story:** aviationweather.gov stops answering. New weather cannot be
ingested, but planning goes on with the last stored data, clearly marked.

1. **Normal state.** Check that everything is green and the data is fresh.

   ```bash
   scripts/demo.sh health                # "status": "ok", metar "ok"
   scripts/demo.sh briefing BCN MAD      # data_quality.stale: false
   ```

2. **Break the source.** Restart the API pointing to a host that does not
   exist. `STALE_AFTER_MIN=1` only makes the data count as stale after one
   minute, so the effect shows during the demo.

   ```bash
   cd api
   AVIATIONWEATHER_BASE_URL=https://aviationweather.invalid/api/site \
   STALE_AFTER_MIN=1 ETL_ENABLED=false \
   uvicorn app.main:create_app --factory
   ```

3. **Run the weather ETL** (in another terminal).

   ```bash
   scripts/demo.sh run metar
   sleep 5
   scripts/demo.sh result metar
   ```

   Expected: `"status": "failed"`, `fetched: 0`, and the error
   `[aviationweather] connection error (ConnectError)`. In the API log, one
   line per attempt (`attempt: 1`, `attempt: 2`, ...) with the backoff between
   them, then `etl run finished` with `"status": "failed"`.

4. **The platform reports it, and keeps working.**

   ```bash
   scripts/demo.sh health                # metar: "degraded", last_error filled in
   scripts/demo.sh briefing BCN MAD      # still 200
   ```

   The briefing is still answered from MongoDB. Its `data_quality` lists the
   METAR with its `age_minutes` and `"stale": true`, so the user knows the
   weather is not current.

5. **Recovery.** Restart the API without the two variables and run the ETL
   again: the run succeeds, `/health` is `ok` and `stale` goes back to `false`.
   Nothing had to be repaired by hand.

### Scenario 1b: the circuit breaker opens

Continue with the source still broken. Each `run metar` makes one failed
call (after its retries). After `CIRCUIT_FAILURE_THRESHOLD` failures in a row
(3 by default) the circuit of aviationweather opens:

```bash
scripts/demo.sh run metar; sleep 5      # repeat until the circuit opens
scripts/demo.sh result metar            # error: "circuit open: calls paused after repeated failures"
scripts/demo.sh health                  # "providers": {"aviationweather": {"circuit": "open", "retry_in_seconds": ...}}
```

While it is open, runs of `metar`, `taf` and `sigmet` fail in milliseconds and
no request leaves the API: the log shows no `external call` lines for them.
After `CIRCUIT_RESET_SECONDS` (300 by default; set it to 30 for the demo) one
trial call goes through. With the source fixed, it succeeds and the circuit
closes (`"circuit": "closed"`); if not, it opens for another period.

## Scenario 2: the database becomes unreachable

**Story:** the API loses its connection to MongoDB.

1. Stop the node the API is connected to:

   ```bash
   docker compose stop mongo1
   scripts/demo.sh health                # HTTP 503, "database": {"status": "down"}
   scripts/demo.sh briefing BCN MAD      # HTTP 503, "code": "database_unavailable"
   ```

   The API process stays up and answers at once with a clear error; it does
   not crash or return a bare 500. Scheduled ETL runs log
   `scheduled etl run not started` and try again on their next turn.

2. Start it again: `docker compose start mongo1`. After a few seconds
   `/health` is back to 200 and the briefing answers again, with no restart of
   the API.

**With the API inside Docker** (once it is added to `docker-compose.yml`) the
API connects to the whole replica set
(`mongodb://mongo1:27017,mongo2:27017,mongo3:27017/?replicaSet=rs0`). Then
`docker compose stop mongo1` makes mongo2 or mongo3 the new primary within
about ten seconds and the API keeps working. The election can be shown with:

```bash
docker compose exec mongo2 mongosh --quiet --eval "rs.status().members.map(m => m.name + ' ' + m.stateStr)"
```

(From the host, `directConnection=true` connects to mongo1 alone, which is
why scenario 2 shows the 503 path rather than the failover.)

## A real incident: AirportMiles blocked on 13 December 2026

On Sunday 13 December 2026, around 22:40, every call to airportmiles.com from
our development network timed out (`curl: (28) Failed to connect`), while
aviationweather.gov answered normally. The domain resolved to Cloudflare
addresses (188.114.96.5, 188.114.97.5) and the same URL answered from outside
Spain. The cause was the blocking of Cloudflare IP addresses by Spanish
internet providers during LaLiga matches. On Monday 14 December the source
answered again with HTTP 200.

What the platform does in that situation:

- the `airports` ETL gives up after three transient failures in a row and its
  run is `failed`;
- airport and route data already stored keep being served;
- the weather ETLs keep working, because they read the ICAO codes from the
  stored airports, not from AirportMiles.

Because airport data changes slowly, the `airports` ETL runs once a day
(`ETL_AIRPORTS_INTERVAL_H=24`), which also lowers the chance of hitting such a
window.
