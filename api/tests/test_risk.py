"""Risk engine: pure functions, no database."""

from datetime import datetime, timedelta, timezone

from app.analytics import geo
from app.analytics.risk import (
    Conditions,
    rate_conditions,
    rate_metar,
    rate_sigmets,
    rate_taf_at,
    route_decision,
    RiskResult,
    worst,
)
from app.data.models import Coordinate, MetarObservation, Sigmet, TafForecast, TafPeriod

T = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)


def h(hours):
    return T + timedelta(hours=hours)


def period(start, end, change="BASE", probability=None, **fields):
    return TafPeriod(time_from=h(start), time_to=h(end), change=change, probability=probability, **fields)


def taf(*periods):
    return TafForecast(icao="LEMD", issue_time=h(-13), valid_from=h(-12), valid_to=h(18),
                       raw="TAF LEMD ...", periods=list(periods), fetched_at=h(-13))


BASE_VFR = period(-12, 18, wind_speed_kt=3, visibility_m=10_000, flight_category="VFR")


# --- conditions -------------------------------------------------------------------

def test_clear_weather_is_ok():
    assert rate_conditions(Conditions("VFR", 8, None, 10_000, None, None)).level == "ok"


def test_thresholds():
    assert rate_conditions(Conditions("IFR", 5)).level == "caution"
    assert rate_conditions(Conditions("LIFR", 5)).level == "severe"
    assert rate_conditions(Conditions("VFR", 20, 28)).level == "caution"
    assert rate_conditions(Conditions("VFR", 36)).level == "severe"


def test_weather_codes():
    thunder = rate_conditions(Conditions("VFR", 5, weather="-TSRA BR"))
    assert thunder.level == "severe" and "thunderstorm" in thunder.reasons
    fog = rate_conditions(Conditions("VFR", 5, weather="FZFG"))
    assert fog.level == "caution" and fog.reasons == ["freezing fog"]  # not also "fog"


def test_old_metar_is_not_rated():
    m = MetarObservation(icao="LEBL", obs_time=T, flight_category="VFR", wind_speed_kt=10,
                         raw="METAR LEBL", fetched_at=T)
    assert rate_metar(m, now=h(1), max_age=timedelta(minutes=90)).level == "ok"
    old = rate_metar(m, now=h(3), max_age=timedelta(minutes=90))
    assert old.level == "unknown" and "180 min old" in old.reasons[0]


def test_no_data_is_unknown():
    assert rate_conditions(Conditions()).level == "unknown"
    assert rate_metar(None).level == "unknown"


def test_metar_rating_keeps_its_basis():
    m = MetarObservation(icao="LEBL", obs_time=T, flight_category="VFR", wind_speed_kt=10,
                         raw="METAR LEBL", fetched_at=T)
    result = rate_metar(m)
    assert result.level == "ok" and result.basis.startswith("METAR LEBL")


# --- TAF ----------------------------------------------------------------------

def test_tempo_overlay_raises_the_level_inside_its_window():
    forecast = taf(BASE_VFR, period(2, 10, "TEMPO", 40, ceiling_ft=400, visibility_m=4000, weather="BR"))
    assert rate_taf_at(forecast, h(1)).level == "ok"
    inside = rate_taf_at(forecast, h(3))
    assert inside.level == "severe"
    assert inside.reasons[0].startswith("TEMPO 40%: LIFR")


def test_unlikely_overlay_counts_one_level_lower():
    forecast = taf(BASE_VFR, period(2, 10, "PROB", 30, visibility_m=600, ceiling_ft=200, weather="FZFG"))
    result = rate_taf_at(forecast, h(4))
    assert result.level == "caution"
    assert "unlikely" in result.reasons[0]


def test_overlay_inherits_base_wind():
    base = period(-12, 18, wind_speed_kt=30, visibility_m=10_000, flight_category="VFR")
    forecast = taf(base, period(2, 10, "TEMPO", None, visibility_m=9000))
    assert rate_taf_at(forecast, h(3)).level == "caution"  # the base wind still applies


def test_fm_and_becmg_change_the_base():
    forecast = taf(BASE_VFR, period(6, 18, "FM", wind_speed_kt=40, visibility_m=10_000),
                   period(12, 14, "BECMG", ceiling_ft=300))
    assert rate_taf_at(forecast, h(5)).level == "ok"
    assert rate_taf_at(forecast, h(7)).level == "severe"  # FM: 40 kt
    after = rate_taf_at(forecast, h(15))
    assert after.level == "severe" and any("LIFR" in r for r in after.reasons)


def test_time_outside_the_taf_is_unknown():
    beyond = rate_taf_at(taf(BASE_VFR), h(30))
    assert beyond.level == "unknown" and beyond.reasons[0].startswith("no forecast that far ahead")
    assert rate_taf_at(None, h(1)).level == "unknown"


# --- en route and decision ----------------------------------------------------------

def sigmet(hazard="TS", polygon=((40.8, -1.5), (40.8, 1.0), (41.9, 1.0), (41.9, -1.5))):
    return Sigmet(fir_id="LECB", series_id="1", hazard=hazard, valid_from=T, valid_to=h(4),
                  polygons=[[Coordinate(lat=a, lon=b) for a, b in polygon]], raw="", fetched_at=T)


def test_route_crosses_sigmet_area():
    bcn, mad = (41.297, 2.078), (40.472, -3.561)
    points = geo.route_points(*bcn, *mad)
    assert geo.sigmet_covers(sigmet(), points)
    assert not geo.sigmet_covers(sigmet(), [bcn])  # the area is west of Barcelona


def test_sigmet_levels():
    assert rate_sigmets([]).level == "ok"
    assert rate_sigmets([sigmet("TURB")]).level == "caution"
    assert rate_sigmets([sigmet("VA")]).level == "severe"


def test_route_decision():
    ok, caution, severe = RiskResult("ok"), RiskResult("caution"), RiskResult("severe")
    unknown = RiskResult("unknown")
    assert route_decision(ok, severe, ok) == "propose_alternatives"
    assert route_decision(severe, ok, ok) == "expect_departure_delay"
    assert route_decision(ok, ok, caution) == "proceed_with_caution"
    assert route_decision(ok, ok, ok) == "proceed"
    assert route_decision(unknown, unknown, ok) == "insufficient_data"
    assert route_decision(ok, unknown, ok, beyond_forecast=True) == "beyond_forecast"
    assert route_decision(ok, severe, ok, beyond_forecast=True) == "propose_alternatives"
    assert worst("unknown", "ok", "caution") == "caution"


def test_haversine_barcelona_madrid():
    assert 480 < geo.haversine_km(41.297, 2.078, 40.472, -3.561) < 490
