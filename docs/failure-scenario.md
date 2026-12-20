# Failure scenarios (N1)

The platform must keep serving its stored data when a dependency fails, and
say how old that data is. This document is the script for the demo. The same
behaviour is checked automatically in `api/tests/test_failures.py`.

All commands run from the repository root with the whole platform started
(`docker compose up -d --build`) and some data loaded (wait a few minutes after
the first start). `scripts/demo.sh` logs in with the admin account and prints
the JSON answers; the same can be followed in the web interface (ETL and
Monitor pages, and the Planner).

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

2. **Break the source.** Restart only the API with the override
   `docker-compose.failure.yml`: the weather URL points to a host that does not
   exist, scheduled runs are off (the demo starts them by hand), stored weather
   counts as stale after one minute and the circuit tries again after 30
   seconds instead of 5 minutes.

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.failure.yml up -d api
   sleep 10                              # the API restarts; MongoDB keeps running
   ```

3. **Run the weather ETL.**

   ```bash
   scripts/demo.sh run metar
   sleep 5
   scripts/demo.sh result metar
   docker compose logs --tail 10 api
   ```

   Expected: `"status": "failed"`, `fetched: 0`, and the error
   `[aviationweather] connection error (ConnectError)`. In the log, one line
   per attempt (`attempt: 1`, `attempt: 2`, ...) with the backoff between them,
   then `etl run finished` with `"status": "failed"`.

4. **The platform reports it, and keeps working.**

   ```bash
   scripts/demo.sh health                # metar: "degraded", last_error filled in
   scripts/demo.sh briefing BCN MAD      # still 200
   ```

   The briefing is still answered from MongoDB. Its `data_quality` lists the
   METAR with its `age_minutes` and `"stale": true`, so the user knows the
   weather is not current.

5. **The circuit breaker opens.** Each run makes one failed call (after its
   retries). After 3 failures in a row (`CIRCUIT_FAILURE_THRESHOLD`) the
   circuit of aviationweather opens:

   ```bash
   scripts/demo.sh run metar; sleep 5
   scripts/demo.sh run metar; sleep 5
   scripts/demo.sh result metar          # error: "circuit open: calls paused after repeated failures"
   scripts/demo.sh health                # "aviationweather": {"circuit": "open", "retry_in_seconds": ...}
   ```

   While it is open, runs of `metar`, `taf` and `sigmet` fail in milliseconds
   and no request leaves the API: the log shows no `external call` lines for
   them. After 30 seconds one trial call goes through; with the source still
   broken, it fails and the circuit opens again.

6. **Recovery.** Start the API again with the normal configuration:

   ```bash
   docker compose up -d api
   sleep 10
   scripts/demo.sh run metar; sleep 5
   scripts/demo.sh result metar          # "status": "success"
   scripts/demo.sh health                # metar "ok"
   ```

   The circuit starts closed, the run succeeds and `stale` goes back to
   `false`. Nothing had to be repaired by hand.

## Scenario 2: a database node fails

**Story:** the MongoDB primary goes down.

1. Stop the primary and watch the election:

   ```bash
   docker compose stop mongo1
   sleep 15
   docker compose exec mongo2 mongosh --quiet --eval "rs.status().members.map(m => m.name + ' ' + m.stateStr)"
   scripts/demo.sh briefing BCN MAD      # still 200
   ```

   The API connects to the whole replica set
   (`mongodb://mongo1:27017,mongo2:27017,mongo3:27017/?replicaSet=rs0`), so it
   follows the new primary, mongo2 or mongo3, without a restart.

2. Stop a second node. With one node left there is no majority and no primary:

   ```bash
   docker compose stop mongo2
   scripts/demo.sh health                # HTTP 503, "database": {"status": "down"}
   scripts/demo.sh briefing BCN MAD      # HTTP 503, "code": "database_unavailable"
   ```

   The API stays up and answers with a clear, retryable error after the
   5-second database timeout (`DATABASE_TIMEOUT_MS`); it does not crash, hang
   or return a bare 500. Scheduled ETL runs log `scheduled etl run not started`
   and try again on their next turn.

3. Start both again: `docker compose start mongo1 mongo2`. After a few seconds
   `/health` is back to 200 and the briefing answers again, with no restart of
   the API.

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
