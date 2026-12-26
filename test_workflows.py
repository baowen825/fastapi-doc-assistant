"""Real LangGraph + disposable SQLite. Only in-process ASGI and mocked evidence."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import json
import logging
import os
from pathlib import Path
import sqlite3
from threading import Barrier, Event
import time
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
import httpx2
from openai import OpenAI

import workflow_engine as engine
import workflow_store as store
from main import app
from repair import RepairInput, suggest_repairs
from start_demo import local_application
from test_repair_copy import order
from test_repair_preview import draft, mixed
from test_multi_tools import batch, call, final
from tool_calling import LookupConsent
from multi_tools import explain_with_tools

ORIGIN = "http://127.0.0.1:8765"
BASE = "/ask/repair/workflows/"
HEADERS = {"Origin": ORIGIN, "X-Assistant-UI": "1", "Sec-Fetch-Site": "same-origin"}


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKFLOW_DIR", str(tmp_path))
    monkeypatch.delenv("WORKFLOW_CONTAINER", raising=False)
    monkeypatch.delenv("WORKFLOW_ORIGIN", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with patch("multi_tools.OpenAI", side_effect=AssertionError("unexpected network")) as wire:
        yield
        wire.assert_not_called()


def browser(application=app):
    return TestClient(application, base_url=ORIGIN, client=("127.0.0.1", 1234), headers=HEADERS)


@pytest.fixture
def client():
    with browser() as c:
        yield c


def service(c):
    return c.app_state["workflows"]


def start(c, data=None, **kwargs):
    payload = {"input": data or mixed(), "idempotency_key": uuid4().hex, **kwargs}
    response = c.post(BASE, json=payload)
    assert response.status_code == 202, response.text[:120]
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def url(row, action=""):
    return BASE + row["run_id"] + action


def wait(c, row, status="awaiting_confirmation"):
    for _ in range(200):
        row = c.get(url(row)).json()
        if row["workflow_status"] != "running":
            break
        time.sleep(.015)
    assert row["workflow_status"] == status, row
    return row


def bind(row, data=None):
    return {"expected_version": row["version"], "expected_revision": row["revision"], "input": data or mixed()}


def approve(i):
    return {"error_index": i, "confirmed": True}


def resume(row, data=None):
    return {**bind(row, data), "idempotency_key": uuid4().hex, "approvals": [approve(1), approve(2)]}


def cancel(row):
    return {"expected_version": row["version"], "idempotency_key": uuid4().hex}


def test_restart_rebind_equivalent_snapshot_subset_receipt_and_cleanup(tmp_path):
    original = mixed()
    with (patch.object(engine, "preview_repairs", wraps=engine.preview_repairs) as trial,
          patch.object(engine, "build_copy", wraps=engine.build_copy) as build,
          patch.object(engine, "explain_with_tools", return_value={
              "route": "explain", "answer": "CANARY", "tool": {
                  "status": "completed", "model_requests": 2, "tool_calls": 1}}) as evidence):
        with browser() as c:
            key = uuid4().hex
            row = wait(c, start(c, original, idempotency_key=key, confirm_evidence_cloud=True))
            db = service(c).connection
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 1000
            assert db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] > 0
            assert not service(c).handles and row["version"] == 2 and not build.called
            assert not (tmp_path / "cases.db").exists()
            cookies = c.cookies
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
        with browser() as c:
            c.cookies.update(cookies)
            assert c.get(url(row)).json() == row
            reordered = json.loads(json.dumps(original, sort_keys=True, indent=2))
            assert c.post(url(row, "/rebind"), json=bind(row, reordered)).json() == row
            for field, value in (("query", {}), ("body", None), ("body", {}), ("path", "/orders/z")):
                changed = deepcopy(original)
                changed["original"][field] = value
                assert c.post(url(row, "/rebind"), json=bind(row, changed)).status_code == 409
            changed = deepcopy(original)
            del changed["original"]["query"]
            assert c.post(url(row, "/rebind"), json=bind(row, changed)).status_code == 409
            request = dict(resume(row), approvals=[approve(1)])
            response = c.post(url(row, "/resume"), json=request)
            result = response.json()
            assert result["workflow_status"] == "completed" and result["version"] == 4
            assert result["checks"] == {"static": "invalid", "demo": "422", "selected": 1, "total": 2}
            assert result.pop("copy_result")["copy"]["path"] == "/orders/123"
            assert c.get(url(row)).json() == result
            assert c.post(url(row, "/resume"), json=request).json() == result
            assert c.post(url(row, "/cancel"), json=cancel(row)).status_code == 409
            assert trial.call_count == evidence.call_count == build.call_count == 1
            for table in ("checkpoints", "writes", "wf_effects"):
                assert not service(c).connection.execute(f"SELECT * FROM {table}").fetchall()


@pytest.mark.parametrize("approvals", [
    [], [approve(1), approve(1)], [approve(3)], [approve(0)], [approve(True)],
    [{"error_index": 1}], [dict(approve(1), confirmed=False)], [dict(approve(1), confirmed=1)],
    *[[dict(approve(1), **{k: "CANARY"})] for k in ("target", "value", "old", "op")],
])
def test_approvals_rejected_before_claim(client, approvals):
    row = wait(client, start(client))
    payload = resume(row)
    res = client.post(url(row, "/resume"), json=dict(payload, approvals=approvals))
    assert res.status_code == 422 and "CANARY" not in res.text
    assert client.get(url(row)).json() == row
    assert client.post(url(row, "/resume"), json=payload).json()["checks"]["static"] == "passed"


def test_replay_key_scope_and_version(client):
    key = uuid4().hex
    row = wait(client, start(client, idempotency_key=key))
    assert client.post(BASE, json={"input": mixed(), "idempotency_key": key}).json() == row
    assert client.post(BASE, json={"input": mixed(), "idempotency_key": key,
                                  "confirm_evidence_cloud": True}).status_code == 409
    payload = resume(row)
    for wrong in ({"expected_version": 1}, {"expected_revision": "a"*64},
                  {"input": dict(mixed(), drafts=[draft("new", 2)])}):
        assert client.post(url(row, "/resume"), json={**payload, **wrong}).status_code == 409
    result = client.post(url(row, "/resume"), json=payload).json()
    assert result["copy_result"]["copy"]["body"]["code"] == "123"
    assert result["checks"]["demo"] == "200"
    for wrong in ({"approvals": [approve(1)]}, {"idempotency_key": uuid4().hex}):
        assert client.post(url(row, "/resume"), json={**payload, **wrong}).status_code == 409


def test_inflight_double_click_and_cancel_during_copy(client, monkeypatch):
    row = wait(client, start(client))
    payload = resume(row)
    entered, release = Event(), Event()
    build = engine.build_copy
    calls = []

    def hold(data):
        calls.append(data)
        entered.set()
        assert release.wait(5)
        return build(data)

    monkeypatch.setattr(engine, "build_copy", hold)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(client.post, url(row, "/resume"), json=payload)
        try:
            assert entered.wait(3)
            again = client.post(url(row, "/resume"), json=payload)
            assert again.status_code == 202 and "copy_result" not in again.json()
            busy = again.json()
            assert busy["phase"] == "finalizing"
            assert client.post(url(row, "/resume"), json=resume(row)).status_code == 409
            assert client.post(url(row, "/cancel"), json=cancel(busy)).status_code == 409
        finally:
            release.set()
        assert "copy_result" in first.result().json()
    assert len(calls) == 1


@pytest.mark.parametrize("other", ["resume", "other_key", "cancel"])
def test_concurrent_claims_one_winner(client, monkeypatch, other):
    row = wait(client, start(client))
    gate = Barrier(2, timeout=4)
    original = service(client).store.claim

    def sync(*args):
        gate.wait()
        return original(*args)

    monkeypatch.setattr(service(client).store, "claim", sync)
    payload = resume(row)
    route = "/cancel" if other == "cancel" else "/resume"
    second = cancel(row) if other == "cancel" else resume(row) if other == "other_key" else payload
    with patch.object(engine, "build_copy", wraps=engine.build_copy) as build, ThreadPoolExecutor(2) as pool:
        a = pool.submit(client.post, url(row, "/resume"), json=payload)
        b = pool.submit(client.post, url(row, route), json=second)
        replies = [a.result(), b.result()]
    counts = sum("copy_result" in r.json() for r in replies)
    if other == "resume":
        assert all(r.status_code in (200, 202) for r in replies) and counts == 1
    else:
        assert sorted(r.status_code for r in replies) == [200, 409]
    assert counts == build.call_count <= 1


def test_cancel_preparing_prevents_preview_and_cannot_revive(client, monkeypatch):
    entered, release = Event(), Event()

    def hold(items, consent, check, **kw):
        entered.set()
        release.wait(4)
        check()
        raise AssertionError

    monkeypatch.setattr(engine, "explain_with_tools", hold)
    with patch.object(engine, "preview_repairs") as trial:
        row = start(client, confirm_evidence_cloud=True)
        try:
            assert entered.wait(3)
            request = cancel(row)
            result = client.post(url(row, "/cancel"), json=request).json()
            assert result["workflow_status"] == "cancelled"
            assert client.post(url(row, "/cancel"), json=request).json() == result
            assert client.post(url(row, "/resume"), json=dict(resume(row), expected_revision="a"*64)).status_code == 409
        finally:
            release.set()
        for _ in range(120):
            if not service(client).executing:
                break
            time.sleep(.01)
        assert client.get(url(row)).json() == result
        trial.assert_not_called()


def test_deadline_keeps_claim_and_slot_until_real_worker_exits(client, monkeypatch):
    entered, release = Event(), Event()
    row = wait(client, start(client))
    payload = resume(row)
    monkeypatch.setattr(engine, "RESUME_SECONDS", .35)
    real = engine.build_copy

    def block(data):
        entered.set()
        release.wait(4)
        return real(data)

    monkeypatch.setattr(engine, "build_copy", block)
    try:
        assert client.post(url(row, "/resume"), json=payload).status_code == 503
        assert entered.is_set() and service(client).handles
        assert client.post(url(row, "/resume"), json=payload).status_code == 202
        assert client.post(url(row, "/cancel"), json=cancel(row)).status_code == 409
    finally:
        release.set()
    assert wait(client, row, "failed")["reason"] == "timeout"


def test_expiry_absolute_and_receipts_pruned(client, monkeypatch):
    service_ = service(client)
    now = time.time()
    monkeypatch.setattr(service_.store, "clock", lambda: now)
    row = wait(client, start(client))
    now += 1799
    assert client.get(url(row)).json() == row
    now += 1
    assert client.post(url(row, "/resume"), json=resume(row)).status_code == 410
    assert client.post(url(row, "/cancel"), json=cancel(row)).status_code == 410
    assert client.get(url(row)).json()["workflow_status"] == "expired"
    service_.sweep()
    now += 86400
    service_.sweep()
    assert client.get(url(row)).status_code == 404


def test_retried_cleanup_and_terminal_cap(client, monkeypatch):
    svc = service(client)
    row = wait(client, start(client))
    with patch.object(svc.saver, "delete_thread", side_effect=RuntimeError("CANARY")):
        assert client.post(url(row, "/cancel"), json=cancel(row)).status_code == 200
        assert svc.store.read(row["run_id"])["needs_cleanup"] == 1
    svc.sweep()
    svc.sweep()
    assert not svc.store.read(row["run_id"])["needs_cleanup"]
    assert not svc.connection.execute("SELECT * FROM writes").fetchall()
    monkeypatch.setattr(store, "MAX_RECEIPTS", 1)
    next_row = wait(client, start(client))
    client.post(url(next_row, "/cancel"), json=cancel(next_row))
    assert client.get(url(row)).status_code == 404


def test_orphaned_preparation_finalization_and_damaged_wait_not_replayed():
    with browser() as c:
        rows = [wait(c, start(c)) for _ in range(3)]
        cookies = c.cookies
        svc = service(c)
        with svc.store.transaction() as db:
            for row, phase in zip(rows, ["preparing", "finalizing"]):
                db.execute("UPDATE wf_runs SET phase=? WHERE id=?", (phase, row["run_id"]))
        svc.saver.delete_thread(svc.store.read(rows[2]["run_id"])["tid"])
    with patch.object(engine, "build_copy") as build, patch.object(engine, "preview_repairs") as preview:
        with browser() as c:
            c.cookies.update(cookies)
            assert all(c.get(url(row)).json()["workflow_status"] == "failed" for row in rows)
            assert not service(c).connection.execute("SELECT * FROM checkpoints").fetchall()
        build.assert_not_called()
        preview.assert_not_called()


def test_checkpoints_wal_pending_writes_and_failures_are_value_free(client, caplog):
    svc = service(client)
    data = mixed()
    data["demo"] = False
    src = data["original"]
    src["query"]["order_id"] = "97531864279"
    src["body"]["code"] = 21835962
    src["body"]["buyer"]["email"] = "[已隐藏]"
    src["document"]["info"]["title"] = "https://CANARY/hidden"
    src["query"]["CANARY_FIELD"] = "CANARY_VALUE"
    src["path"] = "/orders/CANARY"
    data["drafts"][0]["value"] = "Z!"
    row = wait(client, start(client, data))
    db_path = svc.store.path
    wal = Path(str(db_path)+"-wal")
    assert wal.stat().st_size > 0
    tid = svc.store.read(row["run_id"])["tid"]
    graph_history = list(svc.saver.list(engine.config(tid)))
    assert graph_history and any(g.pending_writes for g in graph_history)
    assert "thread_id" not in json.dumps(row) and tid not in json.dumps(row)

    def scan():
        blobs = [db_path.read_bytes(), wal.read_bytes(), repr(graph_history).encode(),
                 json.dumps(row).encode(), caplog.text.encode()]
        for marker in ["CANARY", "97531864279", "21835962", "order_id", "buyer", "[已隐藏]",
                       "/orders/", "https://", '"confirmed"', '"approvals"', '"drafts"']:
            assert all(marker.encode() not in b for b in blobs), marker

    scan()
    with patch.object(engine, "build_copy", side_effect=ValueError("CANARY_EXCEPTION")):
        result = client.post(url(row, "/resume"), json=resume(row, data))
    assert result.json()["workflow_status"] == "failed" and "CANARY" not in result.text
    scan()


def test_info_logging_excludes_testclient_business_values_and_workflow_ids(client, caplog):
    caplog.set_level(logging.INFO)
    data = mixed()
    data["original"]["path"] = "/orders/CANARYLOG"
    row = wait(client, start(client, data))
    assert client.post(url(row, "/resume"), json=resume(row, data)).status_code == 200
    assert "CANARYLOG" not in caplog.text and "order_id=" not in caplog.text
    assert row["run_id"] not in caplog.text
    logging.getLogger("httpx2").info("unrelated request")
    assert "unrelated request" in caplog.text


@pytest.mark.parametrize("enabled", [True, False])
def test_outer_application_owns_exactly_one_lifespan(monkeypatch, enabled):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    with patch.object(engine, "compile_graph", wraps=engine.compile_graph) as compile_graph:
        with browser(local_application(8765, enabled)) as c:
            assert c.get("/health").status_code == 200
            assert compile_graph.call_count == 1
            assert os.environ["LANGSMITH_TRACING"] == os.environ["LANGCHAIN_TRACING_V2"] == "false"
            row = wait(c, start(c))
            assert c.post(url(row, "/cancel"), json=cancel(row)).status_code == 200
            db = service(c).connection
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")


def test_workflow_unavailable_does_not_disable_existing_routes(tmp_path, monkeypatch):
    with patch.object(engine, "compile_graph", side_effect=ImportError("CANARY")):
        with browser() as c:
            assert c.post(BASE, json={}).status_code == 503
            assert c.get("/health").status_code == 200
            assert c.post("/ask/repair/preview", json=mixed()).json()["status"] == "review"
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("private")
    monkeypatch.setenv("WORKFLOW_DIR", str(blocked))
    with browser() as c:
        assert c.get(BASE + "unknown").status_code == 503
        assert c.post("/ask/repair", json=order()).status_code == 200


def test_get_and_import_never_create_files(tmp_path):
    with patch.object(engine, "Store", side_effect=AssertionError) as store_factory:
        c = browser()  # Deliberately omit ASGI startup.
        assert c.get(BASE + "missing").status_code == 503
        store_factory.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_same_origin_cookie_and_strict_json(client):
    row = wait(client, start(client))
    for headers in [{"Origin": "https://example.org"}, {"Host": "foreign.test"},
                    {"Sec-Fetch-Site": "cross-site"}, {"X-Assistant-UI": "0"}]:
        assert client.get(url(row), headers=headers).status_code == 403
    for bad in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}'):
        r = client.post(BASE, content=bad, headers={"content-type": "application/json"})
        assert r.status_code == 422 and r.headers["cache-control"] == "no-store"
    for route in (BASE, url(row, "/rebind"), url(row, "/resume"), url(row, "/cancel")):
        limit = 1024 if route.endswith("/cancel") else 2*1024*1024
        response = client.post(route, content=iter([b" " * limit, b" "]), headers={"content-type":"application/json"})
        assert response.status_code == 413
    for extra in ("confirm_cloud", "selector", "confirmed", "thread_id", "allow_history"):
        assert client.post(BASE, json={"input": mixed(), "idempotency_key": uuid4().hex,
                                       extra: "CANARY"}).status_code == 422
    client.cookies.clear()
    assert client.get(url(row)).status_code == 404
    assert client.post(url(row, "/resume"), json=resume(row)).status_code == 404


def test_non_loopback_requires_explicit_origin(monkeypatch):
    with TestClient(app, base_url=ORIGIN, client=("172.17.0.2", 1234), headers=HEADERS) as c:
        assert c.post(BASE, json={}).status_code == 403
        monkeypatch.setenv("WORKFLOW_ORIGIN", ORIGIN.upper() + "/")
        row = wait(c, start(c))
        assert c.get(url(row), headers={"Origin": ORIGIN.upper()}).status_code == 200


@pytest.mark.parametrize("suffix", ["/path", "?q=1", "#fragment"])
def test_explicit_origin_must_be_an_origin_only(client, monkeypatch, suffix):
    invalid = ORIGIN + suffix
    monkeypatch.setenv("WORKFLOW_ORIGIN", invalid)
    assert client.post(BASE, json={}, headers={"Origin": invalid}).status_code == 403


def test_workflow_errors_preserve_existing_headers(client):
    error = HTTPException(429, headers={"Retry-After": "5", "Cache-Control": "public"})
    with patch("workflow_api.authorize", side_effect=error):
        response = client.post(BASE, json={})
    assert response.status_code == 429 and response.headers["Cache-Control"] == "no-store"
    assert response.headers["Retry-After"] == "5"


def test_docker_requires_explicit_origin_and_writable_volume(monkeypatch):
    monkeypatch.setenv("WORKFLOW_CONTAINER", "1")
    with browser() as c:
        assert c.post(BASE, json={}).status_code == 403
        monkeypatch.setenv("WORKFLOW_ORIGIN", ORIGIN)
        assert wait(c, start(c))["version"] == 2
    docker = Path("Dockerfile").read_text()
    assert "WORKFLOW_CONTAINER=1" in docker and "WORKFLOW_DIR=/app/data/workflows" in docker
    assert "--uid 10001" in docker and "chown app:app /app/data /app/data/workflows" in docker
    for name in ("workflow_protocol", "workflow_store", "workflow_engine", "workflow_api"):
        assert name+".py" in docker and "!"+name+".py" in Path(".dockerignore").read_text()


def test_db_busy_503_and_read_cancel_independent_of_slots(client):
    row = wait(client, start(client))
    svc = service(client)
    with closing(svc.store.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        assert client.post(url(row, "/cancel"), json=cancel(row)).status_code == 503
        db.rollback()
    assert client.get(url(row)).json() == row
    for _ in range(engine.SLOTS):
        assert svc.slots.acquire(blocking=False)
    try:
        assert client.post(BASE, json={"input": mixed(), "idempotency_key": uuid4().hex}).status_code == 429
        assert svc.connection.execute("SELECT COUNT(*) FROM wf_runs").fetchone()[0] == 1
        assert client.post(url(row, "/rebind"), json=bind(row)).status_code == 429
        assert client.post(url(row, "/resume"), json=resume(row)).status_code == 429
        assert client.get(url(row)).json() == row
        assert client.post(url(row, "/cancel"), json=cancel(row)).status_code == 200
    finally:
        for _ in range(engine.SLOTS):
            svc.slots.release()


def test_handle_capacity_degrades_without_leak(client, monkeypatch):
    monkeypatch.setattr(engine, "MAX_HANDLES", 0)
    row = wait(client, start(client), "failed")
    assert row["reason"] == "capacity"
    assert not service(client).handles


def test_preview_hooks_and_rejected_model_reservation(monkeypatch):
    from preview_protocol import PreviewInput
    checks = []
    result = engine.preview_repairs(PreviewInput(**mixed()), check_current=lambda: checks.append(True))
    assert result.status == "review" and len(checks) == 5
    monkeypatch.setenv("DEEPSEEK_API_KEY", "CANARY")
    calls = []

    def veto(number):
        calls.append(number)
        raise RuntimeError("CANARY")

    items = suggest_repairs(RepairInput(**order()), None)["suggestions"]
    with patch("multi_tools.OpenAI") as stub:
        result = explain_with_tools(items, LookupConsent(confirm_cloud=True), reserve_request=veto)
        stub.return_value.__enter__.return_value.chat.completions.create.assert_not_called()
    assert calls == [1] and result["tool"]["model_requests"] == 0
    assert result["tool"]["status"] == "fallback" and "CANARY" not in str(result)


def test_mock_transport_sees_durable_quota_but_no_values_and_resume_never_sends_again(client, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "CANARY_KEY")
    sent = []
    replies = [batch(call(tag="CANARY_TOOL_ID")), final()]

    def transport(request):
        sent.append(request.content)
        with closing(service(client).store.connect()) as db:
            assert db.execute("SELECT COUNT(*) FROM wf_effects WHERE step LIKE 'model-%'").fetchone()[0] == len(sent)
        msg = replies.pop(0)
        reason = "tool_calls" if "tool_calls" in msg else "stop"
        return httpx2.Response(200, json={
            "id": "CANARY_REPLY", "model": "mock", "created": 100, "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": reason, "message": {"role": "assistant", **msg}}]})

    def offline(**kwargs):
        kwargs.pop("http_client").close()
        return OpenAI(http_client=httpx2.Client(transport=httpx2.MockTransport(transport)), **kwargs)

    with patch("multi_tools.OpenAI", offline):
        row = wait(client, start(client, confirm_evidence_cloud=True))
        assert row["review"]["evidence"] == {
            "model_requests": 2, "tool_calls": 1,
            "steps": [{"name":"read_field_constraints", "error_index":1, "status":"ok"}]}
        assert client.post(url(row, "/resume"), json=resume(row)).json()["workflow_status"] == "completed"
    assert len(sent) == 2 and all(b"order_id" not in data and b"/orders/" not in data for data in sent)
    path = service(client).store.path
    assert b"CANARY" not in path.read_bytes() + Path(str(path)+"-wal").read_bytes()


def test_equivalent_binding_salts_and_omission():
    from preview_protocol import PreviewInput
    from workflow_protocol import binding
    def hashed(salt="salt", **extra):
        src = {"detail":order()["detail"], **extra}
        return binding(salt, PreviewInput(original=src))
    assert len({hashed(), hashed(query={}), hashed(body=None), hashed(body={}), hashed("another")}) == 5
    assert hashed(query={"a":1, "b":2}) == hashed(query={"b":2, "a":1})


def test_startup_retries_cleanup_and_recovers_unowned_checkpoint():
    with browser() as c:
        row = wait(c, start(c))
        svc = service(c)
        with patch.object(svc.saver, "delete_thread", side_effect=OSError):
            assert c.post(url(row, "/cancel"), json=cancel(row)).status_code == 200
        with svc.store.transaction() as db:
            db.execute("INSERT INTO checkpoints(thread_id,checkpoint_id) VALUES('orphan','orphan')")
    with browser() as c:
        svc = service(c)
        assert svc.store.read(row["run_id"])["needs_cleanup"] == 0
        assert not svc.connection.execute("SELECT * FROM checkpoints").fetchall()
        assert not svc.connection.execute("SELECT * FROM writes").fetchall()
