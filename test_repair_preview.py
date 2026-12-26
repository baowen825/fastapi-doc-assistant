"""Public preview boundary, in-process demo and isolated copy confirmation."""
from copy import deepcopy
import json
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from contracts import ContractInput, RequestSample, validate_sample
from fastapi_assistant.pairing import Pairings
from fastapi_assistant.safety import non_null
from main import app
from preview_protocol import PreviewInput
from repair import ABSENT, lookup
from repair_copy import request_sample
from test_plugin_inbox import make_app
from test_repair_copy import edit, issue, order, run, T

URL = "/ask/repair/preview"
client = TestClient(app)


def draft(value, index=1):
    return {"error_index": index, "value": value}


def mixed():
    src = deepcopy(order())
    src["body"]["code"] = 123
    src["detail"].append(issue(["body", "code"], "string_type"))
    return {"original": src, "drafts": [draft("ab", 2)], "demo": True}


def preview(payload):
    res = client.post(URL, json=payload)
    assert res.status_code == 200, res.text[:120]
    return res.json()


def test_preview_schema_self_contained_plugin_unchanged(tmp_path):
    paths = app.openapi()["paths"]
    schema = paths[URL]["post"]["requestBody"]["content"]["application/json"]["schema"]
    assert "$ref" not in json.dumps(schema)
    assert set(schema["properties"]) == {"original", "drafts", "demo"}
    assert schema["additionalProperties"] is False
    for suffix in ("", "/copy", "/tool", "/tools"):
        assert "post" in paths["/ask/repair" + suffix]
    plugin, _ = make_app(Pairings(tmp_path / "pairs.json"))
    assert not any(key.endswith("/preview") for key in plugin.openapi()["paths"])
    assert not any(key.startswith("/ask/plugin") for key in paths)


def test_local_http_never_uses_model_copy_or_demo_implicitly():
    src = order()
    with (patch("repair.choose_actions") as choose, patch("main.build_copy") as build,
          patch("repair_copy.TestClient") as demo, patch("order_demo.replay") as rag):
        result = preview({"original": {**src, "use_model": True}})
        for mock in (choose, build, demo, rag):
            mock.assert_not_called()
    assert result["status"] == "review" and result["review"]["recommended_round"] == 1
    assert result["rounds"][0]["check"] == {"static": "passed", "demo": "not_run", "issues": 0}
    assert result["usage"] == {"baseline_checks": 1, "preview_checks": 1, "selector_calls": 0}
    change = edit(T, "abc", "123")
    assert run(src, [{**change, "confirmed": False}]).status_code == 422
    assert run(src, [change]).json()["copy"]["path"] == "/orders/123"


def test_mixed_draft_second_check_uses_fresh_sandbox_each_time():
    with patch("repair_copy.TestClient", wraps=TestClient) as sandbox:
        result = preview(mixed())
    assert sandbox.call_count == 3
    assert result["review"]["baseline"]["demo"] == "422"
    first, second = result["rounds"]
    assert first["steps"][0] == second["steps"][0] == {
        "error_index": 1, "op": "use_same_name_query", "new_codes": []}
    assert first["steps"][1] == {"error_index": 2, "op": "user_draft", "new_codes": ["minLength"]}
    assert second["steps"][1] == {"error_index": 2, "op": "stringify_number", "new_codes": []}
    assert first["check"]["demo"] == "422" and second["check"]["demo"] == "200"
    assert result["review"]["recommended_round"] == 2
    assert result["usage"] == {"baseline_checks": 1, "preview_checks": 2, "selector_calls": 0}
    serialized = json.dumps(result)
    for key in ("copy", "curl", "httpx", "value", "old", "candidate", "target", "confirmed",
                "drafts", "endpoint", "loc", "expected", "order_id", "ab", "code", "123"):
        assert json.dumps(key) not in serialized


@pytest.mark.parametrize("extra", ["confirm_cloud", "confirmed", "target", "allow_history", "selector"])
def test_no_preview_extensions(extra):
    res = client.post(URL, json={"original": order(), extra: "CANARY"})
    assert res.status_code == 422 and "CANARY" not in res.text and "本地预演" in res.text


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "1e999", '1,"value":2'])
def test_raw_draft_json_is_strict(token):
    raw = json.dumps(mixed()).replace('"ab"', token)
    res = client.post(URL, content=raw, headers={"content-type": "application/json"})
    assert res.status_code == 422 and "只读工具" not in res.text


def test_preview_stream_byte_limit():
    raw = json.dumps({"original": order()}).encode().ljust(2 * 1024 * 1024)
    headers = {"content-type": "application/json"}
    assert client.post(URL, content=raw, headers=headers).status_code == 200
    for content in [raw + b" ", iter([raw, b" "])]:
        res = client.post(URL, content=content, headers=headers)
        assert res.status_code == 413 and "本地预演" in res.text


@pytest.mark.parametrize("value", ["", " \t ", "[已隐藏]", "x" * 4001, None, {}, [], 10**15 + 1,
                                   -10**15 - 1, True, "a/b", "..", "a?b", "#", "%2F", "1" * 129,
                                   "1\n", "\r12", "1\0", "abc", 123])
def test_draft_scalar_and_path_gates(value):
    assert client.post(URL, json={"original": order(), "drafts": [draft(value)]}).status_code == 422


@pytest.mark.parametrize("rows", [[draft("1", i)] for i in (0, 2, 21, True, "1")] + [
    [draft("1"), draft("2")], [draft("1")] * 21, [dict(draft("1"), confirmed=True)]])
def test_draft_indices_and_keys(rows):
    assert client.post(URL, json={"original": order(), "drafts": rows}).status_code == 422


@pytest.mark.parametrize("field", ["password", "private_key", "pin", "userName", "billingAddress", "cvv"])
def test_hidden_stops_and_rejects_drafts(field):
    src = order()
    src["detail"] = [issue(["body", field], "missing")]
    assert preview({"original": src})["stop_reason"] == "hidden"
    res = client.post(URL, json={"original": src, "drafts": [draft("CANARY")]})
    assert res.status_code == 422 and "CANARY" not in res.text


@pytest.mark.parametrize("value", ["1\r", "3\n", "5\x00", 4])
def test_query_must_be_single_text(value):
    src = order()
    src["query"]["size"] = "200"
    src["detail"] = [issue(["query", "size"], "less_than_equal")]
    assert client.post(URL, json={"original": src, "drafts": [draft(value)]}).status_code == 422
    src["detail"][0]["loc"].append("nested")
    assert client.post(URL, json={"original": src, "drafts": [draft("2")]}).status_code == 422


@pytest.mark.parametrize("kind", ["integer", "number"])
def test_bool_never_indexes_or_supplies_numbers(kind):
    assert lookup(["a", "b"], [True]) is ABSENT
    src = deepcopy(order())
    src["document"]["components"]["schemas"]["Order"]["properties"]["units"]["type"] = kind
    src["body"]["units"] = "bad"
    src["detail"] = [issue(["body", "units"], "int_type" if kind == "integer" else "float_type")]
    assert client.post(URL, json={"original": src, "drafts": [draft(True)]}).status_code == 422
    assert run(src, [edit(["body", "units"], "bad", True)]).status_code == 422


def test_field_presence_is_not_defaulted():
    src = order()
    del src["query"]
    assert preview({"original": src})["stop_reason"] == "incomplete_sample"
    assert "query" not in request_sample(PreviewInput(original=src).original)
    src["query"] = {}
    result = preview({"original": src})
    assert result["usage"]["baseline_checks"] == 1 and result["stop_reason"] == "needs_input"
    del src["body"]
    src["detail"] = [issue(["body", "code"], "missing")]
    assert preview({"original": src})["stop_reason"] == "incomplete_sample"
    assert "body" not in request_sample(PreviewInput(original=src).original)
    src["body"] = None
    assert request_sample(PreviewInput(original=src).original)["body"] is None
    assert preview({"original": src})["stop_reason"] == "check_request"
    del src["document"]
    assert preview({"original": src})["stop_reason"] == "no_contract"


@pytest.mark.parametrize("phase", [0, 1, 2])
def test_endpoint_checked_in_every_phase(phase):
    src = order()
    paths = src["document"]["paths"]
    operation = paths["/orders/{order_id}"]
    operation["post"]["parameters"][0]["schema"]["minimum"] = 1
    paths["/orders/123"] = deepcopy(operation)
    if phase == 0:
        with patch("preview_evidence.static_check", return_value={"endpoint": "POST /wrong"}):
            result = preview({"original": src})
    else:
        result = preview({"original": src, "drafts": [draft("-1")] if phase == 2 else []})
    assert result["stop_reason"] == "route_changed"
    assert len(result["rounds"]) == max(0, phase - 1)
    assert result["review"]["recommended_round"] is None


@pytest.mark.parametrize("change", [{"method": "GET"}, {"path": "/orders/a/b"}, {"path": "/orders/%31"},
                                    {"path": "/orders/.."}, {"document": {}}])
def test_demo_requires_exact_order(change):
    with patch("repair_copy.TestClient") as sandbox:
        assert client.post(URL, json={"original": {**order(), **change}, "demo": True}).status_code == 422
        sandbox.assert_not_called()


@pytest.mark.parametrize("status,body", [(201, {}), (200, []), (422, {}), (422, {"detail": ["CANARY"]})])
def test_malformed_demo_is_not_retried(status, body):
    with patch("repair_copy.TestClient") as sandbox:
        response = sandbox.return_value.__enter__.return_value.post.return_value
        response.status_code = status
        response.json.return_value = body
        result = preview(mixed())
    assert sandbox.call_count == 1
    assert result["stop_reason"] == "invalid_demo" and "CANARY" not in json.dumps(result)


def test_conflicting_channels_skipped_headers_or_unchanged_errors_stop():
    with patch("preview_evidence.replay_order", return_value={"status": 200, "errors": []}):
        assert preview(mixed())["stop_reason"] == "source_conflict"
    src = order()
    src["query"]["size"] = "101"
    result = preview({"original": src, "demo": True})
    assert result["stop_reason"] == "no_new_evidence" and len(result["rounds"]) == 1
    src["document"]["paths"]["/orders/{order_id}"]["post"]["parameters"].append(
        {"in": "header", "name": "X", "schema": {"type": "string"}})
    result = preview({"original": src})
    assert result["stop_reason"] == "partial" and result["review"]["baseline"]["static"] == "invalid"
    assert result["rounds"] == []


def test_structured_location_preserves_nested_indexes_and_legacy_display():
    src = deepcopy(order())
    src["path"] = "/orders/1"
    src["body"]["tags"] = [4]
    spec = ContractInput(**src)
    sample = RequestSample(query=src["query"], body=src["body"])
    old = validate_sample(spec, sample)["issues"]
    new = validate_sample(spec, sample, include_locations=True)["issues"]
    assert new[0].pop("loc") == ("body", "tags", 0)
    assert old == new and old[0]["field"] == "body.tags[0]"


def test_issue_limit_is_a_controlled_stop():
    src = order()
    src["document"]["components"]["schemas"]["Order"]["required"] = [f"x{i}" for i in range(101)]
    result = preview({"original": src})
    assert result["stop_reason"] == "issue_limit" and result["rounds"] == []


def test_second_round_can_improve_without_claiming_all_errors_are_fixed():
    data = mixed()
    data["original"]["query"]["size"] = "101"
    result = preview(data)
    assert result["stop_reason"] == "improved" and result["review"]["recommended_round"] == 2
    assert result["rounds"][1]["check"] == {"static": "invalid", "demo": "422", "issues": 1}


def test_new_error_without_an_alternative_does_not_start_another_round():
    data = mixed()
    data["original"]["body"]["code"] = 1  # "1" also fails minLength, so no machine candidate.
    result = preview(data)
    assert result["stop_reason"] == "no_alternative" and result["usage"]["preview_checks"] == 1
    assert result["review"]["recommended_round"] is None


def test_nullable_unwrap_is_bounded_and_unambiguous():
    assert non_null(None) == {}
    ambiguous = {"anyOf": [{"type": "number"}, {"type": "string"}, {"type": "null"}]}
    assert non_null(ambiguous) == ambiguous
    schema = {"type": "integer"}
    for _ in range(8):
        schema = {"anyOf": [{"type": "null"}, schema]}
    assert non_null(schema) == {"type": "integer"}
    assert "anyOf" in non_null({"anyOf": [schema, {"type": "null"}]})
