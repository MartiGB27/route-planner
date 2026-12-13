from datetime import datetime, timezone

import pytest

from app.etl.transform.airports import (
    normalize_airport,
    normalize_country_airports,
    normalize_route,
)
from app.etl.transform.common import (
    TransformError,
    flight_category,
    parse_ceiling,
    parse_visibility,
)
from app.etl.transform.metar import normalize_metar, normalize_metars

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

# Real METAR element from aviationweather.gov (LEBL, 9 Dec 2026).
METAR_LEBL = {
    "icaoId": "LEBL", "obsTime": 1796853600, "temp": 8, "dewp": 3, "wdir": 320,
    "wspd": 10, "visib": "6+", "altim": 1026, "metarType": "METAR",
    "rawOb": "METAR LEBL 092200Z 32010KT CAVOK 08/03 Q1026 NOSIG",
    "cover": "CAVOK", "clouds": [], "fltCat": "VFR",
}


# --- common helpers ---------------------------------------------------------

@pytest.mark.parametrize(
    "value, meters",
    [("6+", 10_000), (3, 4828), ("1/2", 805), ("1 1/2", 2414), (None, None)],
)
def test_parse_visibility(value, meters):
    assert parse_visibility(value) == meters


def test_parse_visibility_rejects_garbage():
    with pytest.raises(TransformError):
        parse_visibility("lots")


def test_parse_ceiling_takes_lowest_broken_or_overcast():
    clouds = [{"cover": "FEW", "base": 800}, {"cover": "OVC", "base": 2500},
              {"cover": "BKN", "base": 1200}]
    assert parse_ceiling(clouds) == 1200
    assert parse_ceiling([{"cover": "SCT", "base": 500}]) is None


@pytest.mark.parametrize(
    "visibility_m, ceiling_ft, category",
    [(10_000, None, "VFR"), (10_000, 2500, "MVFR"), (4000, None, "IFR"),
     (10_000, 800, "IFR"), (1000, 3000, "LIFR"), (None, None, None)],
)
def test_flight_category(visibility_m, ceiling_ft, category):
    assert flight_category(visibility_m, ceiling_ft) == category


# --- METAR ------------------------------------------------------------------

def test_normalize_metar_real_record():
    obs = normalize_metar(METAR_LEBL, NOW)
    assert obs.icao == "LEBL"
    assert obs.obs_time == datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)
    assert obs.visibility_m == 10_000
    assert obs.wind_dir_deg == 320 and not obs.wind_variable
    assert obs.flight_category == "VFR"


def test_normalize_metar_variable_wind_and_computed_category():
    raw = METAR_LEBL | {"wdir": "VRB", "fltCat": None, "visib": 2,
                        "clouds": [{"cover": "OVC", "base": 700}]}
    obs = normalize_metar(raw, NOW)
    assert obs.wind_dir_deg is None and obs.wind_variable
    assert obs.flight_category == "IFR"


def test_normalize_metars_keeps_good_and_reports_bad():
    records, errors = normalize_metars([METAR_LEBL, {"rawOb": "broken"}], NOW)
    assert len(records) == 1
    assert len(errors) == 1


# --- airportmiles -------------------------------------------------------------

AIRPORT_BCN = {
    "airport": {
        "iata": "BCN", "icao": "LEBL", "name": "Josep Tarradellas Barcelona-El Prat Airport",
        "municipality": "Barcelona", "city": "Barcelona",
        "country": {"code": "ES", "name": "Spain"}, "latitude": 41.2971,
        "longitude": 2.0785, "elevationM": 4, "size": "large",
        "runways": [{"ids": "06L/24R", "lengthM": 3353, "widthM": 60,
                     "surface": "Asphalt", "lighted": True}],
    },
    "passengers": {"count": 57383969, "period": "2025", "source": "eurostat"},
    "routes": [], "nearby": [],
}


def test_normalize_airport_keeps_only_used_fields():
    airport = normalize_airport(AIRPORT_BCN, NOW)
    assert (airport.iata, airport.icao, airport.country_code) == ("BCN", "LEBL", "ES")
    assert airport.passengers == 57383969
    assert airport.runways[0].length_m == 3353


def test_normalize_country_airports_skips_entries_without_iata():
    raw = {"airports": [
        {"iata": "GMZ", "icao": "GCGM", "name": "La Gomera Airport", "country": "ES",
         "latitude": 28.03, "longitude": -17.21, "size": "small", "passengers": None},
        {"name": "No code field"},
    ]}
    records, errors = normalize_country_airports(raw, NOW)
    assert [a.iata for a in records] == ["GMZ"]
    assert records[0].passengers is None
    assert len(errors) == 1


def test_normalize_route():
    raw = {"key": "BCN-MAD", "from": {"iata": "BCN"}, "to": {"iata": "MAD"},
           "distance": {"km": 484, "nm": 262, "greatCircleKm": 483},
           "flightTime": {"estimateMin": 80}, "co2": {"kgPerPassenger": 111}}
    route = normalize_route(raw, NOW)
    assert (route.origin, route.dest, route.distance_km) == ("BCN", "MAD", 484)
    assert route.flight_time_min == 80


def test_normalize_route_without_distance_fails():
    with pytest.raises(TransformError):
        normalize_route({"from": {"iata": "BCN"}, "to": {"iata": "MAD"}}, NOW)
