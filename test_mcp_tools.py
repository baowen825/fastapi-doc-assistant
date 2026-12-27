"""Offline contracts. These also run in Lite without installing the MCP SDK."""
import json
import socket
from unittest.mock import patch

import pytest
from jsonschema import Draft202012Validator

import mcp_tools as tools
import retrieval
from mcp_tools import execute

CHECK = "check_openapi_sample"
SEARCH = "search_validation_evidence"
REPAIR = "suggest_field_repairs"
DIAG = "diagnose_validation_error"


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(retrieval, "CHUNKS", tmp_path / "chunks.json")
    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("network"))
    monkeypatch.setattr(retrieval, "vector_documents", lambda *a, **kw: pytest.fail("vectors"))
    monkeypatch.setattr(retrieval, "_vector_ready", lambda: pytest.fail("warm check"))


def contract(schema, params=None):
    op = {"parameters": params or [],
          "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}}}
    return {"method": "POST", "path": "/demo",
            "document": {"openapi": "3.1.0", "paths": {"/demo": {"post": op}}}}


def detail(*keys, kind="missing"):
    return {"loc": list(keys), "type": kind}


def test_registry_schemas_and_whitelist():
    assert len(tools.TOOLS) == 4
    for tool in tools.TOOLS.values():
        for model in (tool.inputs, tool.outputs):
            schema = model.model_json_schema()
            Draft202012Validator.check_schema(schema)
            assert schema["additionalProperties"] is False
    assert not Draft202012Validator(tools.Search.model_json_schema()).is_valid({"location": "body"})
    assert "header" not in retrieval.LOCATIONS


@pytest.mark.parametrize("name,args", [
    (DIAG, {"detail": []}),
    (DIAG, {"detail": [detail("body", True)]}),
    (DIAG, {"detail": [detail("body", -1)]}),
    (DIAG, {"detail": [detail("body", 1.0)]}),
    (DIAG, {"detail": [detail("form", "x")]}),
    (DIAG, {"detail": [detail("header", 0)]}),
    (DIAG, {"detail": [detail("body", "x") | {"input": "DO_NOT_ECHO"}]}),
    (SEARCH, {"location": "body"}),
    (SEARCH, {"question": " ", "location": "query", "error_type": "int_type"}),
    (SEARCH, {"question": "missing", "limit": 99}),
    (REPAIR, {"detail": [detail("body")], "use_model": True}),
    (REPAIR, {"detail": [detail("body")], "confirmed": True}),
    (CHECK, {"request": {"body": 1}, "contract": contract({}) | {"file": "private"}}),
    (CHECK, {"request": {"body": float("inf")}, "contract": contract({})}),
])
def test_invalid_inputs(name, args):
    assert execute(name, args) == {"code": "invalid_input"}


@pytest.mark.parametrize("value", ["Bearer test-token", "Basic abc", "prefix bEaReR\ttest-token"])
def test_credentials_in_custom_header(value):
    args = {"contract": contract({}), "request": {"headers": {"X-Custom": value}}}
    assert execute(CHECK, args) == {"code": "unsafe_input"}


def test_depth_limit_before_serialization():
    tree = {}
    for _ in range(1050):
        tree = {"nested": tree}
    with patch.object(tools, "_size") as size:
        assert execute(CHECK, {"request": {"body": tree}}) == {"code": "too_large"}
        size.assert_not_called()


def test_limits_and_local_references():
    for ref in ("http://example.invalid/leak", "file:///private", "../private", "#/paths/x"):
        assert execute(CHECK, {"contract": contract({"$ref": ref}), "request": {}}) == {
            "code": "unsupported_ref"}
    assert execute(CHECK, {"contract": contract({"required": [f"a{i}" for i in range(101)]}),
                           "request": {"body": {}}}) == {"code": "limit"}
    assert execute(SEARCH, {"question": "x" * 501}) == {"code": "too_large"}
    assert execute(SEARCH, {"question": "curl https://example.invalid"}) == {"code": "unsafe_input"}
    sample = {"request": {"body": ["x" * 4000] * 70}, "contract": contract({})}
    assert execute(CHECK, sample) == {"code": "too_large"}


def test_rule_only_and_n7_do_not_open_documents():
    with patch.object(retrieval, "read_documents", side_effect=pytest.fail):
        assert execute(SEARCH, {"question": "我的接口返回了 422 报错，怎么办？"})["status"] == "clarify"
        for area in ("path", "header", "body"):
            result = execute(SEARCH, {"location": area, "error_type": "string_type"})
            assert result["status"] == result["chunks_state"] == "ok"
            assert result["inferences"][0]["code"] == "string_type"
        assert execute(SEARCH, {"location": "header", "error_type": "foo"})["status"] == "empty"


@pytest.mark.parametrize("contents,state,status", [
    (None, "missing", "unavailable"), (b"{", "error", "unavailable"),
    (b"{}", "error", "unavailable"), (b"[{}]", "error", "unavailable"),
    (b" " * (2 * 1024 * 1024) + b"[]", "error", "unavailable"),
    (b"[]", "ok", "empty"),
])
def test_local_index_states(contents, state, status):
    if contents is not None:
        retrieval.CHUNKS.write_bytes(contents)
    found = execute(SEARCH, {"question": "FastAPI HTTPException"})
    assert (found["chunks_state"], found["status"]) == (state, status)
    mixed = execute(SEARCH, {"location": "body", "error_type": "missing"})
    assert mixed["status"] == "degraded" and mixed["chunks_state"] == state
    assert [r["code"] for r in mixed["inferences"]] == ["missing"]
    assert retrieval.retrieve_evidence("example", False, allow_vectors=False).status == status


def test_redirected_index_rejected(monkeypatch):
    path = retrieval.CHUNKS
    monkeypatch.setattr(type(path), "resolve", lambda self: path.with_name("elsewhere"))
    assert execute(SEARCH, {"question": "HTTPException"})["chunks_state"] == "error"


def test_every_official_anchor_with_untrusted_prose():
    assert len(tools.DOCS) == 22
    for url, (anchor, summary) in tools.DOCS.items():
        base = url.split("#")[0]
        chunk = {"title": "PRIVATE_TITLE", "source_url": base,
                 "text": f"## PRIVATE_HEADING {{ #{anchor} }}\nkeyword PRIVATE_BODY"}
        retrieval.CHUNKS.write_text(json.dumps([chunk]), encoding="utf8")
        result = execute(SEARCH, {"question": "keyword"})
        assert result["status"] == "degraded" and result["chunks_state"] == "ok"
        assert result["inferences"] == [
            {"ref": 1, "kind": "official_doc", "code": anchor, "summary": summary}]
        assert "PRIVATE" not in str(result) and "https:" not in str(result)
        chunk["source_url"] = "https://untrusted.invalid/"
        retrieval.CHUNKS.write_text(json.dumps([chunk]), encoding="utf8")
        assert execute(SEARCH, {"question": "keyword"})["status"] == "empty"


@pytest.mark.parametrize("kind,yes,no", [
    ("boolean", ["true", "False", "1", "0", "YES", "no", "y", "n", "T", "f", "on", "off", 0, 1],
     [True, 1.0, 2, "perhaps", None]),
    ("integer", [True, False, 1.0, "+2.0", "-03.000", "5"],
     [{"a": 1}, "abc", "1e2", "5.1", float("inf"), 1.5]),
    ("number", [False, "-.5", "4.2e+5", "+3", "1."], ["ABC", "1e999", "NaN", {}, []]),
])
def test_coercion_table(kind, yes, no):
    schema = {"anyOf": [{"type": "null"}, {"type": kind}]}
    for value in yes:
        assert tools.possible_coercion(schema, value)
    for value in no:
        assert not tools.possible_coercion(schema, value)


def test_only_type_violations_warn_and_omitted_body_differs_from_null():
    spec = contract({"type": "integer", "minimum": 10})
    for value, rule in [("abc", "type"), ({"a": 1}, "type"), (5, "minimum"), (None, "type")]:
        res = execute(CHECK, {"contract": spec, "request": {"body": value}})
        assert not res["coercion"] and "notice" not in res
        assert res["issues"][0]["rule"] == rule
    assert execute(CHECK, {"contract": spec, "request": {}})["issues"][0]["rule"] == "required"


def test_protected_fields_no_values_or_executable_instructions():
    schema = {"type": "object", "properties": {
        "customer_ssn": {"type": "integer"}, "masked": {"type": "integer"},
        "tag": {"enum": ["PRIVATE_ENUM"]}, "stamp": {"const": "PRIVATE_CONST"}}}
    request = {"body": {"customer_ssn": "123", "masked": "[已隐藏]",
                        "tag": "PRIVATE_REAL", "stamp": "PRIVATE_REAL"}}
    result = execute(CHECK, {"contract": contract(schema), "request": request})
    assert len(result["issues"]) == 4 and not result["coercion"]
    for issue in result["issues"][:2]:
        assert issue["loc"] == ["body", "[hidden]"] and issue["hidden"] and not issue["limits"]
    assert not any(s in str(result) for s in ("PRIVATE", "expected", "customer_ssn", "[已隐藏]", "123"))


def test_repair_omitted_query_and_header_only():
    args = {"detail": [detail("query", "item")]}
    assert execute(REPAIR, args)["suggestions"][0]["state"] == "unknown"
    assert execute(REPAIR, args | {"query": {}})["suggestions"][0]["state"] == "absent"
    with patch.object(tools, "suggest_repairs") as fn:
        res = execute(REPAIR, {"detail": [detail("header", "x-region")]})
        fn.assert_not_called()
        assert res["suggestions"][0]["action"] == "check_request"
        assert res["skipped"] == ["header_repair"]


def test_same_name_candidate_only_kind_no_value_and_no_model():
    op = {"parameters": [{"in": "path", "name": "n", "schema": {"type": "integer"}}]}
    args = {"contract": {"method": "GET", "path": "/orders/BAD_VALUE",
                         "document": {"openapi": "3.1.0", "paths": {"/orders/{n}": {"get": op}}}},
            "detail": [detail("path", "n", kind="int_parsing")], "query": {"n": "963258741"}}
    with patch.object(tools, "suggest_repairs", wraps=tools.suggest_repairs) as fn:
        result = execute(REPAIR, args)
        data, complete = fn.call_args.args
        assert not data.use_model and complete is None
    assert result["candidates"] == [{"index": 1, "kind": "same_name_query"}]
    assert all(s not in str(result) for s in ("963258741", "BAD_VALUE", "/orders", "old", "target"))


def test_exception_detail_never_returned():
    with patch.object(tools, "validate_sample", side_effect=RuntimeError("PRIVATE_INTERNAL")):
        assert execute(CHECK, {"contract": contract({}), "request": {}}) == {"code": "internal"}
