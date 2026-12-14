from app.clients.errors import PermanentError, TransientError, is_transient_status


def test_transient_status_codes():
    assert is_transient_status(429)
    assert is_transient_status(503)
    assert not is_transient_status(404)


def test_error_to_dict():
    err = PermanentError("taf", "not found", status_code=404)
    assert err.to_dict()["status_code"] == 404
    assert err.to_dict()["type"] == "PermanentError"


def test_transient_keeps_retry_after():
    err = TransientError("metar", "rate limited", status_code=429, retry_after=30)
    assert err.retry_after == 30