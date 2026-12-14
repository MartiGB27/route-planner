import httpx
import pytest
import respx

from app.clients.airportmiles import AirportMilesClient
from app.clients.aviationweather import AviationWeatherClient
from app.clients.base import build_http_client
from app.clients.errors import PermanentError

AM = "https://am.test/api/v1"
AW = "https://aw.test/api/site"


@respx.mock
async def test_airportmiles_builds_lowercase_urls():
    route = respx.get(f"{AM}/routes/bcn-mad.json").mock(
        return_value=httpx.Response(200, json={"key": "BCN-MAD"})
    )
    async with build_http_client() as http:
        data = await AirportMilesClient(http, AM).get_route("BCN", "MAD")
    assert data["key"] == "BCN-MAD"
    assert route.called


async def test_airportmiles_rejects_bad_codes_without_calling():
    async with build_http_client() as http:
        client = AirportMilesClient(http, AM)
        with pytest.raises(ValueError):
            await client.get_airport("BARCELONA")
        with pytest.raises(ValueError):
            await client.get_country("../etc")


@respx.mock
async def test_aviationweather_sends_ids_and_format():
    route = respx.get(f"{AW}/metar").mock(
        return_value=httpx.Response(200, json=[{"icaoId": "LEBL"}, {"icaoId": "LEMD"}])
    )
    async with build_http_client() as http:
        data = await AviationWeatherClient(http, AW).get_metar(["lebl", "LEMD"])
    assert [d["icaoId"] for d in data] == ["LEBL", "LEMD"]
    params = route.calls.last.request.url.params
    assert params["ids"] == "LEBL,LEMD"
    assert params["format"] == "json"


@respx.mock
async def test_aviationweather_no_data_is_empty_list():
    respx.get(f"{AW}/taf").mock(return_value=httpx.Response(204))
    async with build_http_client() as http:
        assert await AviationWeatherClient(http, AW).get_taf("LEBL") == []


@respx.mock
async def test_aviationweather_unexpected_shape_is_permanent():
    respx.get(f"{AW}/metar").mock(return_value=httpx.Response(200, json={"error": "x"}))
    async with build_http_client() as http:
        with pytest.raises(PermanentError):
            await AviationWeatherClient(http, AW).get_metar("LEBL")