import httpx
import pytest
import respx

from app.clients.base import build_http_client, parse_retry_after, request_json
from app.clients.errors import PermanentError, TransientError

URL = "https://example.test/data.json"


async def call(**kwargs):
    async with build_http_client() as client:
        return await request_json(client, URL, source="test", backoff_base=0, **kwargs)


@respx.mock
async def test_returns_json_on_success():
    respx.get(URL).mock(return_value=httpx.Response(200, json={"ok": True}))
    assert await call() == {"ok": True}


@respx.mock
async def test_retries_on_503_then_succeeds():
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=[1, 2])]
    )
    assert await call() == [1, 2]
    assert route.call_count == 2


@respx.mock
async def test_retries_on_429_with_retry_after():
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    assert await call() == {"ok": True}
    assert route.call_count == 2


@respx.mock
async def test_does_not_retry_on_404():
    route = respx.get(URL).mock(return_value=httpx.Response(404))
    with pytest.raises(PermanentError) as info:
        await call()
    assert info.value.status_code == 404
    assert route.call_count == 1


@respx.mock
async def test_gives_up_after_max_attempts():
    route = respx.get(URL).mock(return_value=httpx.Response(500))
    with pytest.raises(TransientError):
        await call(max_attempts=3)
    assert route.call_count == 3


@respx.mock
async def test_timeout_is_transient():
    route = respx.get(URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    with pytest.raises(TransientError):
        await call(max_attempts=2)
    assert route.call_count == 2


@respx.mock
async def test_204_returns_none():
    respx.get(URL).mock(return_value=httpx.Response(204))
    assert await call() is None


@respx.mock
async def test_invalid_json_is_permanent():
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>"))
    with pytest.raises(PermanentError):
        await call()


def test_parse_retry_after():
    assert parse_retry_after("30") == 30
    assert parse_retry_after(None) is None
    assert parse_retry_after("not a date") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0  # past date