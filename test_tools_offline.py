"""Privacy, optional dependencies, read-only storage and deployment boundaries."""
import ast
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from case_history import database
from init_db import init_sqlite
from evidence import Evidence
from fastapi_assistant.events import safe_key
from fastapi_assistant.safety import is_private_key, safe_limits
from main import app
from repair import RepairInput, suggest_repairs
import retrieval
from tool_protocol import ANCHORS, search_validation_evidence
from tool_calling import safe_limits as lookup_limits


@pytest.mark.parametrize("key", [
    "private_key", "creditCard", "address", "credential", "Bearer", "passphrase",
    "pinCode", "security_code", "pin", "otp", "cvv", "ssn", "username", "real_name",
    "customer_ssn", "otp_code", "userPin", "X_CSRF", "姓名",
])
def test_shared_privacy_excludes_complete_field(key):
    assert is_private_key(key) and not safe_key(key)
    data = RepairInput.model_validate({"detail": [{"loc": ["body", key], "type": "int_parsing"}],
                                      "body": {key: "CANARY"}})
    row = suggest_repairs(data, None)["suggestions"][0]
    assert row["state"] == "hidden" and "CANARY" not in str(row)
    assert not is_private_key("shipping")


@pytest.mark.parametrize("bad", [-1, 0.5, 1.0, False, 10**15 + 1, float("nan"), float("inf"),
                                 float("-inf"), 10**1000, "4", {}, []])
def test_scalar_filter_strict(bad):
    raw = dict.fromkeys(("minLength", "maxLength", "minItems", "maxItems"), bad)
    raw.update(type="integer", description="CANARY", maximum=float("inf"),
               exclusiveMinimum=True, minimum=-1.2, exclusiveMaximum=10**15)
    expected = {"type": "integer", "minimum": -1.2, "exclusiveMaximum": 10**15}
    assert safe_limits(raw) == lookup_limits({"state": "found", "constraints": raw}) == expected
    assert safe_limits({"maxLength": 0, "minItems": 10**15}) == {"maxLength": 0, "minItems": 10**15}


def test_nullable_nested_fields_and_parameter():
    def nullable(inner):
        return {"anyOf": [{"type": "null"}, inner]}

    shape = nullable({"type": "integer", "minimum": 4})
    document = {"openapi": "3.1.0", "paths": {"/items": {"post": {
        "parameters": [{"in": "query", "name": "n", "schema": shape}],
        "requestBody": {"content": {"application/json": {"schema": nullable({
            "type": "object", "properties": {"qty": shape}})}}}}}}}
    raw = {"method": "POST", "path": "/items", "document": document, "query": {"n": "bad"},
           "body": {"qty": "bad"}, "detail": [
               {"loc": ["query", "n"], "type": "int_parsing"},
               {"loc": ["body", "qty"], "type": "int_parsing"}]}
    rows = suggest_repairs(RepairInput.model_validate(raw), None)["suggestions"]
    assert all(row["constraints"] == {"type": "integer", "minimum": 4} for row in rows)
    raw["body"]["qty"] = None
    assert suggest_repairs(RepairInput.model_validate(raw), None)["suggestions"][1]["action"] == "check_request"


def doc(location):
    url = next(iter(ANCHORS[(location, "missing")]))
    return Evidence(id="doc:" + url, title="CANARY_TITLE", content="CANARY_CONTENT required",
                    source_url=url, metadata={"note": "CANARY_NOTE"}, source_type="official_doc")


def search(location="body", kind="missing"):
    return search_validation_evidence([{"target": [location, "CANARY_FIELD"], "type": kind}], 1)


@pytest.mark.parametrize("bad", ["unknown", "json_invalid", "custom_canary"])
def test_no_unknown_queries(bad):
    with patch("retrieval.read_documents") as read, patch("retrieval.vector_documents") as vec, \
            patch("retrieval.bm25") as bm:
        assert search(kind=bad) == {"error_index": 1, "status": "empty", "items": []}
        assert retrieval.retrieve_for_error("body", bad).status == "empty"
        read.assert_not_called()
        vec.assert_not_called()
        bm.assert_not_called()


@pytest.mark.parametrize("exc", [FileNotFoundError, ImportError, OSError, RuntimeError, ValueError, sqlite3.Error])
def test_vector_errors_preserve_keyword_evidence(exc):
    with patch("retrieval._vector_ready", return_value=True), \
            patch("retrieval.vector_documents", side_effect=exc("CANARY")), \
            patch("retrieval.read_documents", return_value=[doc("body")]):
        data = search()
        assert data["status"] == "degraded"
        assert {i["fact"] for i in data["items"]} == {"body_required", "missing"}
        assert "CANARY" not in str(data)


def test_cold_vector_skips_import_and_network(monkeypatch):
    monkeypatch.delitem(sys.modules, "build_index", raising=False)
    with patch("retrieval.vector_documents") as vec, patch("socket.socket.connect") as connect, \
            patch("retrieval.read_documents", side_effect=OSError):
        assert search() == {"error_index": 1, "status": "degraded",
                            "items": [{"kind": "error_rule", "ref": 1, "fact": "missing"}]}
        vec.assert_not_called()
        connect.assert_not_called()


def test_embedding_loader_only_uses_local_files(monkeypatch):
    import build_index
    factory = Mock(side_effect=OSError("empty cache"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=factory))
    with patch("socket.socket.connect") as connect, pytest.raises(OSError):
        build_index.load_embedding_model.__wrapped__()
    assert factory.call_args.kwargs["local_files_only"] is True
    connect.assert_not_called()


def test_fact_whitelist_rejects_cross_location_unknown_origin_and_history():
    good = doc("query")
    extras = [doc("body"), good.model_copy(update={"source_type": "history"}),
              good.model_copy(update={"source_url": "https://CANARY/#required-query-parameters"}),
              retrieval.rule_evidence("int_parsing")]
    with patch("tool_protocol.retrieve_for_error", return_value=retrieval.SearchResult("mixed", extras)):
        assert search("query")["status"] == "empty"
        extras.extend([good, good, retrieval.rule_evidence("missing")])
        data = search("query")
    assert data == {"error_index": 1, "status": "ok", "items": [
        {"ref": 1, "kind": "official_doc", "fact": "query_required"},
        {"ref": 2, "kind": "error_rule", "fact": "missing"}]}


@pytest.mark.parametrize("empty", [False, True])
def test_case_read_failure_is_controlled_and_never_creates_database(tmp_path, monkeypatch, empty):
    monkeypatch.setenv("CASES_BACKEND", "sqlite")
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "cases.db"
    if empty:
        path.touch()
    client = TestClient(app)
    for response in (client.get("/cases"), client.get("/cases/3"),
                     client.post("/cases/matches", json={"detail": [{"loc": ["body"], "type": "missing"}]})):
        assert response.status_code == 503 and str(path) not in response.text
    assert path.exists() == empty
    if empty:
        assert path.stat().st_size == 0


def test_initialized_history_reads_and_explicit_writes(tmp_path, monkeypatch):
    monkeypatch.setenv("CASES_BACKEND", "sqlite")
    monkeypatch.chdir(tmp_path)
    init_sqlite()
    client = TestClient(app)
    saved = client.post("/cases", json={"title": "订单", "error": "422"})
    assert saved.status_code == 200
    case_id = saved.json()["id"]
    result = client.put(f"/cases/{case_id}/resolution", json={"note": "已复测", "verified": True})
    assert result.status_code == 200
    with database(readonly=True) as db:
        row = db.execute("SELECT note FROM case_resolutions WHERE case_id=?", (case_id,)).fetchone()
        assert row["note"] == "已复测"
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM cases")


def test_dockerfile_copies_runtime_import_graph():
    root = Path(__file__).resolve().parent
    copied = {part for line in (root / "Dockerfile").read_text().splitlines() if line.startswith("COPY ")
              for part in line.split()[1:-1] if part.endswith(".py")}
    ignore = (root / ".dockerignore").read_text().splitlines()
    assert "!fastapi_assistant/" in ignore and "!fastapi_assistant/*.py" in ignore
    assert all("!" + f in ignore for f in copied if "/" not in f)
    for name in copied:
        code = ast.parse((root / name).read_text(encoding="utf8"))
        for node in ast.walk(code):
            base = Path()
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module] if node.module else [alias.name for alias in node.names]
                if node.level:
                    base = Path(name).parents[node.level - 1]
            else:
                continue
            for module in modules:
                target = base.joinpath(*module.split("."))
                file = target / "__init__.py" if (root / target).is_dir() else target.with_suffix(".py")
                if (root / file).is_file():
                    assert file.as_posix() in copied
    assert {"tool_protocol.py", "multi_tools.py", "fastapi_assistant/safety.py"} <= copied
