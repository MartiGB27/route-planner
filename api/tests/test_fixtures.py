"""Run the transforms on the real responses saved in tests/fixtures/.

They catch a change in the shape of the public APIs. Refresh the fixtures
with the curl commands in the README; a missing file skips its test.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.etl.transform.airports import normalize_airport, normalize_country_airports, normalize_route
from app.etl.transform.metar import normalize_metars
from app.etl.transform.sigmet import normalize_sigmets
from app.etl.transform.taf import normalize_tafs

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime.now(timezone.utc)


def load(name):
    path = FIXTURES / name
    if not path.exists() or path.stat().st_size == 0:
        pytest.skip(f"fixture {name} not saved")
    return json.loads(path.read_text())


def test_real_metar():
    records, errors = normalize_metars(load("metar_lebl.json"), NOW)
    assert records and not errors


def test_real_taf():
    records, errors = normalize_tafs(load("taf_lemd.json"), NOW)
    assert records and not errors
    assert records[0].periods


def test_real_sigmet_feed():
    raw = load("sigmet.json")
    records, errors = normalize_sigmets(raw, NOW)  # whole world: a stress test
    assert len(records) + len(errors) == len(raw)
    assert len(errors) <= len(raw) // 10  # at most 10 % unusable


def test_real_airportmiles():
    assert normalize_airport(load("airport_bcn.json"), NOW).icao == "LEBL"
    assert normalize_route(load("route_bcn_mad.json"), NOW).distance_km > 0
    records, _ = normalize_country_airports(load("country_spain.json"), NOW)
    assert any(a.iata == "MAD" for a in records)
