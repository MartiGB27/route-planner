from datetime import datetime, timezone

import pytest

from app.etl.transform.common import TransformError
from app.etl.transform.sigmet import filter_by_firs, normalize_sigmet, normalize_sigmets
from app.etl.transform.taf import normalize_taf, normalize_tafs

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


def utc(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


# Real TAF from aviationweather.gov (LEMD, 13 Dec 2026), fields trimmed.
TAF_LEMD = {
    "icaoId": "LEMD", "issueTime": "2026-12-13T11:00:00.000Z",
    "validTimeFrom": 1797163200, "validTimeTo": 1797271200,
    "rawTAF": "TAF LEMD 131100Z 1312/1418 VRB03KT CAVOK TX12/1315Z TNM02/1406Z "
              "PROB40 TEMPO 1402/1410 4000 BR BKN004 PROB30 TEMPO 1403/1410 0600 FZFG VV002",
    "fcsts": [
        {"timeFrom": 1797163200, "timeTo": 1797271200, "fcstChange": None,
         "probability": None, "wdir": "VRB", "wspd": 3, "wgst": None, "visib": "6+",
         "vertVis": None, "wxString": None,
         "clouds": [{"cover": "NSC", "base": None, "type": None}]},
        {"timeFrom": 1797213600, "timeTo": 1797242400, "fcstChange": "TEMPO",
         "probability": 40, "wdir": None, "wspd": None, "wgst": None, "visib": 2.49,
         "vertVis": None, "wxString": "BR",
         "clouds": [{"cover": "BKN", "base": 400, "type": None}]},
        {"timeFrom": 1797217200, "timeTo": 1797242400, "fcstChange": "TEMPO",
         "probability": 30, "wdir": None, "wspd": None, "wgst": None, "visib": 0.37,
         "vertVis": 200, "wxString": "FZFG",
         "clouds": [{"cover": "OVX", "base": None, "type": None}]},
    ],
}

# Real SIGMET from the global feed (13 Dec 2026), coordinates trimmed.
SIGMET_WAAF = {
    "icaoId": "WAAA", "firId": "WAAF", "firName": "WAAF UJUNG PANDANG",
    "issueTime": "2026-12-13T09:05:00.000Z", "validTimeFrom": 1797152700,
    "validTimeTo": 1797174300, "sigmetType": "OBS", "seriesId": "16", "hazard": "VA",
    "qualifier": "ERUPTION MT DUKONO", "base": 0, "top": 7000, "geom": "AREA",
    "coords": [{"lon": 127.967, "lat": 1.633}, {"lon": 125.817, "lat": 0.7}],
    "dir": "SW", "spd": "15", "chng": "NC", "rawSigmet": "WVID21 WAAA 130905 ...",
}


# --- TAF --------------------------------------------------------------------

def test_normalize_taf_validity_and_periods():
    taf = normalize_taf(TAF_LEMD, NOW)
    assert taf.icao == "LEMD"
    assert taf.issue_time == utc(13, 11)
    assert (taf.valid_from, taf.valid_to) == (utc(13, 12), utc(14, 18))
    assert [p.change for p in taf.periods] == ["BASE", "TEMPO", "TEMPO"]


def test_taf_base_period_is_vfr_with_variable_wind():
    base = normalize_taf(TAF_LEMD, NOW).periods[0]
    assert base.wind_variable and base.wind_dir_deg is None
    assert base.visibility_m == 10_000 and base.ceiling_ft is None
    assert base.flight_category == "VFR"


def test_taf_tempo_periods_keep_probability_and_category():
    _, mist, fog = normalize_taf(TAF_LEMD, NOW).periods
    assert (mist.probability, mist.visibility_m, mist.ceiling_ft) == (40, 4007, 400)
    assert mist.flight_category == "LIFR"  # ceiling under 500 ft
    assert mist.wind_speed_kt is None  # unchanged from the base period
    # OVX has no base: the vertical visibility is the ceiling.
    assert (fog.ceiling_ft, fog.visibility_m, fog.weather) == (200, 595, "FZFG")


def test_normalize_tafs_reports_bad_records():
    records, errors = normalize_tafs([TAF_LEMD, {"icaoId": "LEBL"}], NOW)
    assert len(records) == 1 and len(errors) == 1


# --- SIGMET -----------------------------------------------------------------

def test_normalize_sigmet_real_record():
    sigmet = normalize_sigmet(SIGMET_WAAF, NOW)
    assert (sigmet.fir_id, sigmet.series_id, sigmet.hazard) == ("WAAF", "16", "VA")
    assert (sigmet.base_ft, sigmet.top_ft) == (0, 7000)
    assert sigmet.movement_dir == "SW" and sigmet.movement_speed_kt == 15
    assert [len(p) for p in sigmet.polygons] == [2]


def test_sigmet_dash_means_not_given():
    sigmet = normalize_sigmet(SIGMET_WAAF | {"dir": "-", "spd": "0"}, NOW)
    assert sigmet.movement_dir is None and sigmet.movement_speed_kt == 0


def test_normalize_sigmets_keeps_only_wanted_firs():
    spanish = SIGMET_WAAF | {"firId": "LECB", "seriesId": "1"}
    broken_elsewhere = {"firId": "SAMF"}  # missing validity, but not ours
    records, errors = normalize_sigmets(
        [SIGMET_WAAF, spanish, broken_elsewhere], NOW, firs=["LECB", "LECM", "GCCC"]
    )
    assert [s.fir_id for s in records] == ["LECB"]
    assert errors == []


def test_filter_by_firs():
    records, _ = normalize_sigmets([SIGMET_WAAF], NOW)
    assert filter_by_firs(records, ["lecb"]) == []
    assert len(filter_by_firs(records, ["waaf"])) == 1


def test_sigmet_without_validity_fails():
    with pytest.raises(TransformError):
        normalize_sigmet({"firId": "LECB"}, NOW)


def test_sigmet_crossing_180_has_several_polygons():
    raw = SIGMET_WAAF | {"coords": [
        [{"lon": 180, "lat": -5}, {"lon": 170, "lat": -10}, {"lon": 180, "lat": -5}],
        [{"lon": 180, "lat": -5}, {"lon": 187.4, "lat": -8}, {"lon": 180, "lat": -5}],
    ]}
    assert [len(p) for p in normalize_sigmet(raw, NOW).polygons] == [3, 3]


def test_sigmet_with_odd_coords_still_loads():
    sigmet = normalize_sigmet(SIGMET_WAAF | {"coords": "UNK"}, NOW)
    assert sigmet.polygons == []
