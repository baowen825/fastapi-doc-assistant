"""Local pairing, browser session, demo and retention checks (no model access)."""
import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_assistant import setup
from fastapi_assistant.events import Diagnostic, FieldError
from fastapi_assistant.pairing import Pairings
from order_example import api as orders, GOOD
from plugin_inbox import PluginInbox


ROOT = "/ask/plugin"
UI = {"X-Assistant-UI": "1"}
LOCAL = "http://127.0.0.1:8765"


def packet(number="123"):
    field = FieldError(loc=["path", "order_id"], type="int_parsing", value="abc",
                       constraints={"type": "integer"}, query_candidate=number)
    return Diagnostic(method="POST", route="/orders/{order_id}", errors=[field])


def make_app(pairs, port=8765, **kwargs):
    app = FastAPI()
    inbox = PluginInbox(port, pairs, **kwargs)
    app.include_router(inbox.router)
    return app, inbox


@pytest.fixture
def pairs(tmp_path):
    return Pairings(tmp_path / "private" / "pairs.json")


def ui(app, port=8765):
    client = TestClient(app, base_url=f"http://127.0.0.1:{port}",
                        client=("127.0.0.1", 4444), headers=UI)
    token = client.get(ROOT + "/session").json()["session"]
    client.headers["X-Assistant-Session"] = token
    return client


def test_three_real_requests_opened_out_of_order_do_not_share_candidates(pairs):
    app, _ = make_app(pairs)
    with ui(app) as client:
        data = client.post(ROOT + "/demo").json()
        ids = data["ids"]
        assert len(set(ids)) == 3 and data["identical_responses"] is True
        assert not hasattr(orders.state, "fastapi_assistant")
        prefix = ROOT + "/projects/demo/recent"
        summary = client.get(prefix)
        assert summary.headers["cache-control"] == "no-store"
        assert [row["diagnostic_id"] for row in summary.json()] == ids[::-1]
        for index, expected in [(2, "456"), (0, None), (1, "123")]:
            event = client.get(prefix + "/" + ids[index]).json()
            assert event["diagnostic_id"] == ids[index]
            item = event["suggestions"][0]
            assert item.get("candidate") == expected
            assert item["old"] == "abc" and item["target"] == ["path", "order_id"]
            if expected is None:
                assert item["action"] == "ask_user" and "真实订单" in item["instruction"]
            else:
                assert item["action"] == "confirm_candidate" and item["source"] == "query.order_id"
        assert client.delete(prefix).status_code == 200
        assert client.get(prefix).json() == []
        assert client.get(prefix + "/" + ids[0]).status_code == 404


def test_project_pairings_revoke_access_and_never_mix_rows(pairs):
    app, inbox = make_app(pairs)
    with ui(app) as client:
        for name in ("shop", "second"):
            assert client.post(ROOT + "/projects/" + name).status_code == 200
        assert client.post(ROOT + "/projects/demo").status_code == 400
        assert client.post(ROOT + "/projects/not.valid").status_code == 400
        assert client.post(ROOT + "/projects/shop").status_code == 409
        response = client.get(ROOT + "/projects")
        assert response.json() == ["demo", "second", "shop"]
        assert pairs.get("shop")["secret"] not in response.text
        assert pairs.get("shop") != pairs.get("second")
        first = packet()
        inbox.record("shop", first)
        inbox.record("second", packet("999"))
        assert client.get(ROOT + "/projects/second/recent/" + first.diagnostic_id).status_code == 404
        assert client.get(ROOT + "/projects/shop/recent/" + first.diagnostic_id).status_code == 200
        assert client.delete(ROOT + "/projects/shop").status_code == 200
        assert pairs.get("shop") is None
        assert client.get(ROOT + "/projects/shop/recent").status_code == 404
        assert len(client.get(ROOT + "/projects/second/recent").json()) == 1
        assert client.post(ROOT + "/projects/shop").status_code == 200
        assert client.get(ROOT + "/projects/shop/recent").json() == []
        assert client.delete(ROOT + "/projects/demo").status_code == 400
        # Pairings can survive restart, while reports and UI session cannot.
        restarted, _ = make_app(Pairings(pairs.path))
        with ui(restarted) as other:
            assert other.get(ROOT + "/projects").json() == response.json()
            assert other.get(ROOT + "/projects/second/recent").json() == []
            assert other.get(ROOT + "/projects", headers=client.headers).status_code == 403


def test_retention_cap_is_per_project_and_expiry_covers_detail(pairs):
    now = [1000.0]
    app, inbox = make_app(pairs, clock=lambda: now[0])
    with ui(app) as client:
        first = packet()
        inbox.record("demo", first)
        for i in range(100):
            last = packet(str(i))
            inbox.record("demo", last)
        prefix = ROOT + "/projects/demo/recent"
        assert client.get(prefix + "/" + first.diagnostic_id).status_code == 404
        assert len(client.get(prefix).json()) == 100
        now[0] += 1799
        assert client.get(prefix + "/" + last.diagnostic_id).status_code == 200
        now[0] += 1
        assert client.get(prefix + "/" + last.diagnostic_id).status_code == 404
        assert client.get(prefix).json() == []


def test_local_only_no_id_without_session_and_no_foreign_origin(pairs):
    app, _ = make_app(pairs)
    with ui(app) as client:
        identifier = client.post(ROOT + "/demo").json()["ids"][0]
        path = ROOT + "/projects/demo/recent/" + identifier
        for header in ({"Host": "other.test"}, {"Origin": "http://other.test"},
                       {"Sec-Fetch-Site": "cross-site"}, {"X-Assistant-UI": ""}):
            assert client.get(ROOT + "/session", headers=header).status_code == 403
            assert client.get(path, headers=header).status_code == 403
        assert client.get(path, headers={"X-Assistant-Session": ""}).status_code == 403
        assert client.post(ROOT + "/events", json=packet().model_dump()).status_code == 403
        assert client.get(path, headers={"Origin": LOCAL}).status_code == 200
    with TestClient(app, base_url=LOCAL, client=("192.0.2.10", 8888), headers=UI) as remote:
        assert remote.get(ROOT + "/session").status_code == 403


def test_unpaired_setup_is_inert(monkeypatch, pairs):
    monkeypatch.setattr("fastapi_assistant.pairing.default_file", lambda: pairs.path)
    app = FastAPI()
    app.include_router(orders.router)
    before = app.exception_handlers.copy()
    assert setup(app, project="shop") is None
    assert before == app.exception_handlers
    assert TestClient(app).post("/orders/abc?page=1", json=GOOD).status_code == 422


def test_delivery_rejects_unverified_or_oversized_or_unsanitized_envelopes(pairs):
    from fastapi_assistant.pairing import proof
    app, _ = make_app(pairs)
    with ui(app) as client:
        client.post(ROOT + "/projects/shop")
        key = pairs.get("shop")["secret"]

        def post(raw, secret=key):
            header = {"X-Project": "shop", "X-Proof": proof(secret, b"event", raw)}
            return client.post(ROOT + "/events", headers=header, content=raw)

        event = packet()
        raw = event.model_dump_json().encode()
        assert post(raw, "00" * 32).status_code == 403
        assert post(b"x" * 32769).status_code == 413
        for extra in ({"authorization": "secretMarker"}, {"input": {"personal": 42}}):
            rejected = post(json.dumps({**event.model_dump(), **extra}).encode())
            assert rejected.status_code == 400 and "secretMarker" not in rejected.text
        assert post(raw).status_code == 204
        assert post(raw).status_code == 409
        assert len(client.get(ROOT + "/projects/shop/recent").json()) == 1


def test_nested_value_is_not_reported_as_redacted_or_used_for_a_sibling(pairs):
    app, inbox = make_app(pairs)
    with ui(app) as client:
        sample = packet()
        sample.errors = [FieldError(loc=["body", "items", 0, "quantity"], type="int_parsing",
                                    value="abc", constraints={"type":"integer"}),
                         FieldError(loc=["body", "items", 1, "quantity"], type="int_parsing",
                                    constraints={"type":"integer"})]
        inbox.record("demo", sample)
        result = client.get(ROOT + "/projects/demo/recent/" + sample.diagnostic_id)
        first, second = result.json()["suggestions"]
        assert first["state"] == "found" and first["old"] == "abc"
        assert second["state"] == "unknown" and "old" not in second
        assert first["target"] == sample.errors[0].loc


def test_real_loopback_delivery_revocation_and_offline(monkeypatch, pairs):
    monkeypatch.setattr("fastapi_assistant.pairing.default_file", lambda: pairs.path)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app, _ = make_app(pairs, port)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
    worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    worker.start()
    try:
        until = time.monotonic() + 5
        while not server.started and time.monotonic() < until:
            time.sleep(0.02)
        assert server.started
        with ui(app, port) as client:
            project = ROOT + "/projects/shop"
            assert client.post(project).status_code == 200
            assert pairs.get("shop")["port"] == port
            shop = FastAPI()
            shop.include_router(orders.router)
            tracker = setup(shop, project="shop", allow_fields={"query.order_id", "path.order_id"})
            business = TestClient(shop)
            target = "/orders/abc?page=1&order_id=123"
            assert business.post(target, json=GOOD).status_code == 422
            assert tracker.flush(3) and tracker.dropped == 0
            records = client.get(project + "/recent").json()
            assert len(records) == 1 and "123" not in pairs.path.read_text().replace(pairs.get("shop")["secret"], "").replace(str(port), "")
            item = client.get(project + "/recent/" + records[0]["diagnostic_id"]).json()
            assert item["suggestions"][0]["candidate"] == "123"
            assert client.delete(project).status_code == 200
            assert client.post(project).status_code == 200
            assert business.post(target, json=GOOD).status_code == 422
            assert tracker.flush(3) and tracker.dropped == 1
            assert client.get(project + "/recent").json() == []
    finally:
        server.should_exit = True
        worker.join(5)
        sock.close()
    assert business.post(target, json=GOOD).status_code == 422
    assert tracker.flush(3) and tracker.dropped == 2
