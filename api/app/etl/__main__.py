"""Run ETLs once against the real APIs, with in-memory storage.

    python -m app.etl                    # airports, then metar, taf and sigmet
    python -m app.etl airports metar     # only these, in this order

Useful to check the sources and the settings without starting the API.
"""

from __future__ import annotations

import argparse
import asyncio
import logging

from app.data.store import MemoryStore
from app.etl.config import get_etl_settings
from app.etl.runner import ETL_CLASSES, build_runner


async def main(sources: list[str]) -> int:
    store = MemoryStore()
    runner = build_runner(store, get_etl_settings())
    failed = 0
    for source in sources:
        run = await runner.run_now(source, triggered_by="cli")
        failed += run.status == "failed"
        print(f"\n{source:9} {run.status:8} fetched={run.fetched} stored={run.stored}")
        for error in run.errors[:10]:
            print(f"  - {error}")

    airports = await store.list_airports()
    print(f"\nStored airports: {len(airports)}")
    for iata in get_etl_settings().airports[:5]:
        airport, metar = await store.get_airport(iata), None
        if airport and airport.icao:
            metar = await store.latest_metar(airport.icao)
        if metar:
            print(f"  {iata} {metar.icao}  {metar.flight_category:4}  {metar.raw}")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sources", nargs="*", choices=list(ETL_CLASSES), default=list(ETL_CLASSES))
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    raise SystemExit(asyncio.run(main(args.sources)))
