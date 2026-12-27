"""Real SDK pipes. The Lite job has no optional SDK, the MCP job requires it."""
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Thread

import pytest
from jsonschema import Draft202012Validator

from eval_v27 import CASES_PATH, build_ephemeral_apps
from mcp_tools import NOTICE, TOOLS

pytest.importorskip("mcp", reason="Lite 未安装 requirements-mcp.txt")
SERVER = Path(__file__).resolve().with_name("mcp_server.py")
META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {}}
FORBIDDEN = ("CANARY", "otp_code", "customer_ssn", "x-api-token", "api_token",
             "Bearer ", "Authorization", "[已隐藏]", "Traceback", "example.invalid")

# The second run uses the same server with an empty corpus even on a Full checkout.
# Both the warm-index probe and any attempt to search vectors must fail the test.
COLD = """
import pathlib, runpy, socket, sys
sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent))
import retrieval
retrieval.CHUNKS = pathlib.Path.cwd() / 'missing.json'
def forbidden(*args, **kwargs):
    raise AssertionError('CANARY')
retrieval._vector_ready = retrieval.vector_documents = forbidden
def audit(event, args):
    # Windows asyncio creates its internal wakeup pipe via socket.socketpair().
    if (event == 'socket.connect' and sys.platform == 'win32'
            and sys._getframe(1).f_code is socket.socketpair.__code__
            and args[1][0] in ('127.0.0.1', '::1')):
        return
    if event in ('socket.connect', 'socket.getaddrinfo', 'subprocess.Popen', 'sqlite3.connect'):
        forbidden()
    if event == 'import' and args[0].split('.')[0] in ('chromadb', 'sentence_transformers', 'build_index', 'search_docs'):
        forbidden()
sys.addaudithook(audit)
runpy.run_path(sys.argv[1], run_name='__main__')
"""


def clean(line):
    assert all(secret not in line for secret in FORBIDDEN)


@pytest.fixture(scope="module", params=["legacy", "modern"])
def wire(request, tmp_path_factory):
    modern = request.param == "modern"
    folder = tmp_path_factory.mktemp("stdio")
    command = [sys.executable, "-B", "-u", "-X", "utf8"]
    if modern:
        command += ["-c", COLD]
    env = dict(os.environ, PYTHON_DOTENV_DISABLED="1", HF_HUB_OFFLINE="1")
    env.pop("DEEPSEEK_API_KEY", None)
    child = subprocess.Popen([*command, str(SERVER)], cwd=folder, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             encoding="utf8")
    lines = Queue()
    def read_lines():
        for line in child.stdout:
            lines.put(line)
        lines.put(None)

    reader = Thread(target=read_lines, daemon=True)
    reader.start()
    serial = 0

    def rpc(method, params=None, notify=False):
        nonlocal serial
        params = dict(params or {})
        if modern:
            params["_meta"] = META
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            serial += 1
            payload["id"] = serial
        child.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        child.stdin.flush()
        if not notify:
            line = lines.get(timeout=40)
            assert line is not None, "stdio ended before reply"
            clean(line)
            response = json.loads(line)
            assert response["id"] == serial and response["jsonrpc"] == "2.0"
            return response

    try:
        if modern:
            assert "2026-07-28" in rpc("server/discover")["result"]["supportedVersions"]
        else:
            info = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "offline", "version": "1"}})
            assert info["result"]["protocolVersion"] == "2025-11-25"
            rpc("notifications/initialized", notify=True)
        items = rpc("tools/list")["result"]["tools"]
        assert len(items) == 4 and {t["name"] for t in items} == set(TOOLS)
        for item in items:
            assert item["annotations"] == {"readOnlyHint": True, "openWorldHint": False,
                                           "destructiveHint": False, "idempotentHint": True}
        schemas = {t["name"]: Draft202012Validator(t["outputSchema"]) for t in items}
        unknown = rpc("tools/call", {"name": "unknown_CANARY", "arguments": {}})
        assert unknown["error"]["code"] == -32602

        def call(name, args, error=None):
            res = rpc("tools/call", {"name": name, "arguments": args})["result"]
            assert res.get("isError", False) == bool(error)
            structured = res["structuredContent"]
            assert json.loads(res["content"][0]["text"]) == structured
            clean(str(structured))
            if error:
                assert structured == {"code": error}
            else:
                schemas[name].validate(structured)
                assert structured["verified"] == [] and "skipped" in structured
            return structured

        yield call, modern
    finally:
        child.stdin.close()
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise
        reader.join(timeout=3)
        clean(child.stderr.read())
        assert child.returncode == 0 and not reader.is_alive()
        assert lines.get_nowait() is None and lines.empty()
        assert not list(folder.iterdir())


@pytest.fixture(scope="module")
def samples():
    apps = build_ephemeral_apps()
    return {c["id"]: {"contract": {"method": c["method"], "path": c["bad_path"],
                                   "document": apps[c["id"]].openapi()},
                      "request": {"query": c["bad_query"], "body": c["bad_body"],
                                  "headers": c["bad_headers"]}}
            for c in json.loads(CASES_PATH.read_text(encoding="utf8")) if c["id"] in apps}


@pytest.mark.parametrize("case,rule,skipped", [
    ("N1", "required", "pattern"), ("N3", "maximum", "format"), ("N8", "maxLength", None),
])
def test_contract_boundaries(wire, samples, case, rule, skipped):
    call, _ = wire
    result = call("check_openapi_sample", samples[case])
    assert result["static_status"] == "invalid"
    assert rule in {i["rule"] for i in result["issues"]}
    if skipped:
        assert skipped in result["skipped"] and result["status"] == "partial"
    if case == "N8":
        assert "SUMMER2026EXTRA" not in str(result)
        assert result["issues"][1]["rule"] == "minItems"


def test_n4_and_runtime_coercion_examples(wire, samples):
    call, _ = wire
    output = call("check_openapi_sample", samples["N4"])
    assert [w["loc"] for w in output["coercion"]] == [["query", "spicy"], ["body", "servings"]]
    params = [{"in": "query", "name": k, "schema": {"type": v}}
              for k, v in (("active", "boolean"), ("size", "integer"))]
    schema = {"type": "array", "items": {"type": "integer"}}
    op = {"parameters": params, "requestBody": {"content": {"application/json": {"schema": schema}}}}
    spec = {"method": "POST", "path": "/sample",
            "document": {"openapi": "3.1.0", "paths": {"/sample": {"post": op}}}}
    sample = {"query": {"active": "yes", "size": "2.0"}, "body": ["5", True, {}, "abc"]}
    result = call("check_openapi_sample", {"contract": spec, "request": sample})
    assert [w["index"] for w in result["coercion"]] == [1, 2, 3, 4]
    assert result["notice"] == NOTICE and len(result["issues"]) == 6
    assert all(w["retest_required"] and w["code"] == "possible" for w in result["coercion"])


def test_n6_credentials_and_required_header(wire, samples):
    call, _ = wire
    call("check_openapi_sample", samples["N6"], "unsafe_input")
    spec = samples["N6"]["contract"]
    sample = dict(samples["N6"]["request"], headers={"x-region": "x"})
    result = call("check_openapi_sample", {"contract": spec, "request": sample})
    assert [i["loc"] for i in result["issues"]] == [["header", "x-region"], ["body", "replicas"]]
    param = {"in": "header", "name": "Authorization", "required": True, "schema": {"type": "string"}}
    small = {"method": "GET", "path": "/x", "document": {"openapi": "3.1.0",
             "paths": {"/x": {"get": {"parameters": [param]}}}}}
    result = call("check_openapi_sample", {"contract": small, "request": {}})
    assert result["static_status"] == "partial" and result["issues"] == []
    assert result["skipped"] == ["sensitive_header"]
    call("check_openapi_sample", {"contract": small, "request": {"headers": {
        "X-API-Token": "CANARY"}}}, "unsafe_input")


def test_redaction_and_original_indices(wire):
    call, _ = wire
    detail = [{"loc": ["header", "x-region"], "type": "string_too_short"},
              {"loc": ["body", "lines", 2, "count"], "type": "string_type"},
              {"loc": ["body", "otp_code"], "type": "missing"},
              {"loc": ["header", "x-api-token"], "type": "missing"},
              {"loc": ["body", "customer_ssn"], "type": "missing"},
              {"loc": ["body", "masked"], "type": "CANARY"}]
    facts = call("diagnose_validation_error", {"detail": detail})["facts"]
    assert facts[1]["loc"] == ["body", "lines", 2, "count"]
    assert all(f["loc"][1] == "[hidden]" and f["hidden"] for f in facts[2:5])
    body = {"lines": [{}, {}, {"count": 845931}], "masked": "[已隐藏]"}
    result = call("suggest_field_repairs", {"detail": detail, "body": body})
    assert "845931" not in str(result)
    assert result["candidates"] == [{"index": 2, "kind": "stringify_number"}]
    assert [s["index"] for s in result["suggestions"]] == list(range(1, 7))
    assert result["suggestions"][0]["action"] == "check_request"
    assert result["suggestions"][-1]["hidden"] and result["skipped"] == ["header_repair"]


def test_n7_and_cold_index(wire):
    call, modern = wire
    search = "search_validation_evidence"
    assert call(search, {"question": "我的接口返回了 422 报错，怎么办？"})["status"] == "clarify"
    assert call(search, {"location": "header", "error_type": "missing"})["status"] == "ok"
    result = call(search, {"location": "body", "error_type": "missing"})
    assert result["status"] == "degraded"
    if modern:
        assert result["chunks_state"] == "missing"
        assert call(search, {"question": "FastAPI HTTPException"})["status"] == "unavailable"


def test_bad_parameters_and_next_call_still_works(wire):
    call, _ = wire
    name = "search_validation_evidence"
    call(name, {"question": "test", "history": "CANARY"}, "invalid_input")
    call(name, {"question": "a" * (2 * 1024 * 1024)}, "too_large")
    tree = {}
    for _ in range(35):
        tree = {"x": tree}
    call("check_openapi_sample", {"request": {"body": tree}}, "too_large")
    call("check_openapi_sample", {"contract": {"document": {"$ref": "https://example.invalid"}}},
         "unsupported_ref")
    assert call(name, {"question": "int_type"})["status"] == "ok"
