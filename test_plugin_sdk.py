"""The SDK should be safe to attach to a user's existing FastAPI application."""
import json
from threading import Event

import pytest
from fastapi import FastAPI, Path
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from fastapi_assistant import setup
from order_example import api as orders, GOOD


FIELDS = {"path.order_id", "query.order_id"}
BASE = "/orders/abc?page=1"


def sample_app():
    app = FastAPI()
    app.include_router(orders.router)
    return app


def test_different_requests_keep_original_response_and_exact_context():
    original = TestClient(sample_app()).post(BASE, json=GOOD)
    assert original.status_code == 422
    app = sample_app()
    events = []
    tracker = setup(app, send=events.append, allow_fields=FIELDS)
    with TestClient(app) as client:
        for suffix in ("", "&order_id=123", "&order_id=456"):
            response = client.post(BASE + suffix, json=GOOD)
            assert response.status_code == 422
            assert response.content == original.content
            assert response.headers == original.headers
        assert client.post("/orders/789?page=1", json=GOOD).status_code == 200
    assert tracker.flush(3)
    assert len({e.diagnostic_id for e in events}) == len(events) == 3
    assert all((e.method, e.route) == ("POST", "/orders/{order_id}") for e in events)
    errors = [e.errors[0] for e in events]
    assert [i.query_candidate for i in errors] == [None, "123", "456"]
    for item in errors:
        assert item.loc == ["path", "order_id"]
        assert item.type == "int_parsing"
        assert item.value == "abc"
        assert item.constraints == {"type": "integer"}


def test_opt_in_identifier_is_correlated_and_no_values_by_default():
    app = sample_app()
    events = []
    setup(app, send=events.append, include_id=True)
    with TestClient(app) as client:
        response = client.post(BASE + "&order_id=987", json=GOOD)
    assert app.state.fastapi_assistant.flush(3)
    data = response.json()
    assert data["diagnostic_id"] == events[0].diagnostic_id
    assert int(response.headers["content-length"]) == len(response.content)
    assert data["detail"][0]["loc"] == ["path", "order_id"]
    assert events[0].errors[0].value is None
    assert events[0].errors[0].query_candidate is None


@pytest.mark.parametrize("asynchronous", [True, False])
def test_original_custom_handler_is_called_exactly_once(asynchronous):
    app = sample_app()
    hits, events = [], []

    def original(request, exc):
        hits.append(exc.errors()[0]["type"])
        return JSONResponse({"custom": True}, 409, {"x-custom": "kept"})

    async def async_original(request, exc):
        return original(request, exc)

    app.add_exception_handler(RequestValidationError, async_original if asynchronous else original)
    tracker = setup(app, send=events.append, include_id=True)
    assert setup(app, send=events.append) is tracker
    response = TestClient(app).post(BASE, json=GOOD)
    assert response.json() == {"custom": True}
    assert response.status_code == 409 and response.headers["x-custom"] == "kept"
    assert tracker.flush(3) and hits == ["int_parsing"] and len(events) == 1


def test_no_headers_cookies_raw_inputs_or_private_fields_even_if_allowlisted():
    from fastapi import Cookie, Header
    from pydantic import BaseModel

    class Credentials(BaseModel):
        password: int
        api_key: int
        contact_email: int
        units: int
        other: str

    app = FastAPI()

    @app.post("/account")
    def read(credentials: Credentials, authorization: int = Header(), sid: int = Cookie()):
        return "ok"

    events = []
    tracker = setup(app, send=events.append,
                    allow_fields={"body.password", "body.api_key", "body.contact_email", "body.units"})
    with TestClient(app, cookies={"sid": "cookieMarker"}) as client:
        response = client.post("/account?token=linkMarker",
                               headers={"authorization": "Bearer authMarker"},
                               json={"password": "passMarker", "api_key": "keyMarker",
                                     "contact_email": "mailMarker", "units": "not_number",
                                     "other": "bodyMarker"})
    assert response.status_code == 422
    assert tracker.flush(3)
    packet = events[0].model_dump_json()
    assert "Marker" not in packet
    assert "authorization" not in packet and "password" not in packet and "api_key" not in packet
    assert "contact_email" not in packet and "cookie" not in packet and "input" not in packet
    assert len(events[0].errors) == 1
    field = events[0].errors[0]
    assert field.constraints == {"type": "integer"} and field.value == "not_number"


def test_unknown_keys_and_untrusted_values_never_become_metadata():
    app = sample_app()
    events = []
    tracker = setup(app, send=events.append, allow_fields=FIELDS | {"body.units"})
    response = TestClient(app).post(
        BASE + "&order_id=123&order_id=456",
        json={**GOOD, "units": "Bearer bodyMarker", "rawMarker": "ignored"},
    )
    assert response.status_code == 422 and tracker.flush(3)
    packet = events[0].model_dump_json()
    assert "Marker" not in packet
    assert events[0].errors[0].query_candidate is None
    assert all(error.loc[-1] != "units" or error.value is None for error in events[0].errors)


def test_nested_schema_is_reduced_to_one_failing_field():
    app = sample_app()
    events = []
    tracker = setup(app, send=events.append)
    TestClient(app).post("/orders/10?page=1&size=900", json={**GOOD, "code": "a", "tags": [9]})
    assert tracker.flush(3)
    assert {tuple(i.loc): i.constraints for i in events[0].errors} == {
        ("body", "code"): {"type": "string", "minLength": 3},
        ("body", "tags", 0): {"type": "string"},
        ("query", "size"): {"type": "integer", "minimum": 1, "maximum": 100},
    }
    assert "sample@example.org" not in events[0].model_dump_json()


def test_bounded_queue_offline_sender_and_broken_schema_do_not_break_host():
    app = sample_app()
    started, release = Event(), Event()

    def offline(event):
        started.set()
        release.wait(5)
        raise ConnectionRefusedError

    tracker = setup(app, send=offline, queue_size=1)
    with TestClient(app) as client:
        try:
            assert client.post(BASE, json=GOOD).status_code == 422
            assert started.wait(2)
            for _ in range(3):
                assert client.post(BASE, json=GOOD).status_code == 422
            assert tracker.dropped == 2 and not tracker.flush(0.01)
        finally:
            release.set()
        assert tracker.flush(3) and tracker.dropped == 4
        app.openapi = lambda: 1 / 0
        assert client.post(BASE, json=GOOD).status_code == 422
        assert tracker.flush(3)


def test_invalid_json_becomes_one_body_marker_and_no_fragment_is_retained():
    app = sample_app()
    events = []
    tracker = setup(app, send=events.append)
    response = TestClient(app).post("/orders/1?page=1", content='{"secretMarker":',
                                    headers={"content-type": "application/json"})
    assert response.status_code == 422 and tracker.flush(3)
    assert len(events) == 1
    field = events[0].errors[0]
    assert field.type == "json_invalid" and field.loc == ["body"]
    assert "secretMarker" not in events[0].model_dump_json()


def test_even_explicit_pin_and_passphrase_fields_are_omitted():
    app = FastAPI()

    @app.get("/sample")
    def sample(pin: int, passphrase: int, size: int):
        return size

    events = []
    tracker = setup(app, send=events.append, allow_fields={"query.pin", "query.passphrase"})
    result = TestClient(app).get("/sample?pin=private&passphrase=veryprivate&size=x")
    assert result.status_code == 422 and tracker.flush(3)
    assert [e.loc for e in events[0].errors] == [["query", "size"]]
    assert "private" not in events[0].model_dump_json()


def test_limit_constraints_no_enum_examples_or_descriptions():
    app = FastAPI()

    @app.get("/items/{count}")
    def item(count: int = Path(ge=2, le=10, description="descriptionMarker")):
        return count

    events = []
    tracker = setup(app, send=events.append)
    TestClient(app).get("/items/0")
    assert tracker.flush(3)
    assert events[0].errors[0].constraints == {"type": "integer", "minimum": 2, "maximum": 10}
    assert "Marker" not in json.dumps(events[0].model_dump())
