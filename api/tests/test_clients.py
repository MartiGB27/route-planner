from app.clients.errors import TransientError, PermanentError, is_transient_status

assert is_transient_status(503) and is_transient_status(429)
assert not is_transient_status(404)
assert isinstance(TransientError("metar", "timeout"), Exception)
assert PermanentError("taf", "not found", status_code=404).to_dict()["status_code"] == 404