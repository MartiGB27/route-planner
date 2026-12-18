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

| Endpoint | Users | Req/s | Median (ms) | p95 (ms) | Errors |
|---|---|---|---|---|---|
| briefing (before) | 10 | | | | |
| briefing (before) | 50 | | | | |
| briefing (after) | 10 | | | | |
| briefing (after) | 50 | | | | |
| overview (before) | 10 | | | | |
| overview (before) | 50 | | | | |
| overview (after) | 10 | | | | |
| overview (after) | 50 | | | | |
| sigmets (before) | 10 | | | | |
| sigmets (before) | 50 | | | | |
| sigmets (after) | 10 | | | | |
| sigmets (after) | 50 | | | | |

Bottleneck found:

Improvement applied:
