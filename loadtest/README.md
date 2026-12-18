# Load test (N2)

Locust, against our own API only: the route briefing, the country overview,
the alternatives, the SIGMETs and `/health`, at two load levels, 60 seconds each.

Measure **before** applying the `perf/batch-latest-weather` branch (overview and
alternatives make one database query per airport), then apply it and measure
again: that is the improvement to report.

## Setup

```bash
cd api && source .venv/bin/activate
pip install -e ".[loadtest]"
cd ..
```

Start the platform (`docker compose up --build`) and let the ETLs run once
(about two minutes), so the analytics have data to read.

## Run

```bash
mkdir -p loadtest/results
locust -f loadtest/locustfile.py --host http://localhost:8000 \
       --headless -u 10 -r 5 -t 60s --csv loadtest/results/before_u10
locust -f loadtest/locustfile.py --host http://localhost:8000 \
       --headless -u 50 -r 10 -t 60s --csv loadtest/results/before_u50
```

`-u` is the number of concurrent users, `-r` how many start per second.
Without `--headless`, Locust opens a web UI at http://localhost:8089 with live
charts, useful for screenshots.

## What to report

From `loadtest/results/*_stats.csv`, for each endpoint and load level:

| Column in the CSV | Report as |
|---|---|
| `Requests/s` | Throughput (requests per second) |
| `50%` | Median latency (ms) |
| `95%` | 95th percentile latency (ms) |
| `Failure Count` / `Request Count` | Error rate |

Then find the bottleneck, apply one improvement, run the same two levels again
(`--csv loadtest/results/after_u10`, `after_u50`) and compare before and after
in the report.

## Results

Measured on 18 December 2026 on a laptop, with the whole platform in Docker
Compose (one API worker, a three-node MongoDB replica set) and 182 METARs
stored. Each run lasted 60 seconds. Median and p95 are in milliseconds.
There were no errors in any run.

| Endpoint | Users | Req/s before | Req/s after | Median before | Median after | p95 before | p95 after |
|---|---|---|---|---|---|---|---|
| overview | 10 | 1.8 | 1.9 | 33 | **17** | 55 | **32** |
| overview | 50 | 8.8 | 8.8 | 23 | **11** | 60 | **26** |
| alternatives | 10 | 1.2 | 1.2 | 27 | **22** | 49 | **41** |
| alternatives | 50 | 5.9 | 5.7 | 21 | **14** | 47 | **32** |
| briefing (control) | 10 | 3.1 | 3.0 | 18 | 20 | 32 | 33 |
| briefing (control) | 50 | 15.0 | 14.9 | 9 | 12 | 28 | 31 |
| sigmets (control) | 10 | 1.2 | 1.1 | 15 | 16 | 24 | 24 |
| sigmets (control) | 50 | 5.3 | 5.9 | 7 | 9 | 23 | 33 |

Raw files: `results/before_u10_stats.csv`, `results/before_u50_stats.csv`,
`results/after_u10_stats.csv`, `results/after_u50_stats.csv`.

Throughput is the same before and after because each simulated user waits
between requests: the load is set by the number of users, not by how fast the
API answers. Latency is what shows the change.

The first 5 to 10 seconds of every run are dominated by the logins: Argon2 is
slow on purpose (about 0.2 s alone, 0.5 s with 50 users logging in at once),
which is why the p98 and above of every endpoint are around 400-500 ms.

**Bottleneck found:** the country overview read the latest METAR of each
airport with one query per airport (N+1: one query per stored Spanish airport),
and the alternatives did the same for the METAR, the TAF and the route of each
candidate airport.

**Improvement applied:** the latest METAR or TAF of every airport is read in
two round trips whatever the number of airports: an aggregation that MongoDB
answers from the `(icao, time)` index alone (`DISTINCT_SCAN`, checked with
`explain`), then the matching documents. The routes of an origin are read in
one query. The overview median halved (33 → 17 ms with 10 users, 23 → 11 ms
with 50) and the alternatives dropped by a fifth to a third, while the
endpoints that were not changed (briefing, SIGMETs) stayed within a few
milliseconds of their earlier values, which is the measurement noise.

**Why index-only.** A first version grouped whole documents
(`$first: "$$ROOT"`), which makes MongoDB read the whole stored history of every
airport to keep one document each: fewer round trips, but each one reads more,
and the cost grows with the retained history (up to 35 days of METARs). The
final version reads one index entry per airport, however much history is kept.

Check that MongoDB uses the index:

```bash
docker compose exec mongo1 mongosh route_planner --quiet --eval 'JSON.stringify(db.metar.explain().aggregate([{$match:{icao:{$in:["LEBL","LEMD","LEPA"]}}},{$sort:{icao:1,obs_time:-1}},{$group:{_id:"$icao",newest:{$first:"$obs_time"}}}]))' | grep -o DISTINCT_SCAN | head -1
```
