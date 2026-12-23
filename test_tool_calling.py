"""Exercise SDK serialization offline, including malformed and out-of-scope calls."""
from copy import deepcopy
import json
from unittest.mock import patch

import httpx2
from openai import OpenAI
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_assistant.events import Diagnostic, FieldError
from fastapi_assistant.pairing import Pairings
from main import app
from order_example import api
from plugin_inbox import PluginInbox
import tool_calling as tc

PATH = "/ask/repair/tool"
TOOL = "read_field_constraints"
client = TestClient(app)


def order():
    return {"method": "POST", "path": "/orders/abc", "query": {"order_id": "789654"},
            "body": {"secret": "hidden-value"}, "document": deepcopy(api.openapi()),
            "detail": [{"loc": ["path", "order_id"], "type": "int_parsing"}]}


def call(args='{"error_index":1}', name=TOOL, tag="call_xyz"):
    return {"type": "function", "id": tag, "function": {"name": name, "arguments": args}}


def response(*calls, text=None, finish=None):
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = list(calls)
    return {"id": "response-id", "object": "chat.completion", "created": 100, "model": "deepseek-flash",
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60},
            "choices": [{"index": 0, "finish_reason": finish or ("tool_calls" if calls else "stop"),
                         "message": msg}]}


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "unit-test-key")
    requests = []
    replies = [response(call()), response(text="应填写整数，请确认候选值。")]

    def transport(request):
        assert request.url.host == "api.deepseek.com"
        requests.append(json.loads(request.content))
        reply = replies.pop(0)
        if callable(reply):
            reply = reply()
        if reply == "timeout":
            raise httpx2.ReadTimeout("DO_NOT_LEAK", request=request)
        if isinstance(reply, int):
            return httpx2.Response(reply, json={"error": {"message": "DO_NOT_LEAK"}})
        return httpx2.Response(200, json=reply)

    def offline(**kwargs):
        assert kwargs["max_retries"] == 0
        with kwargs.pop("http_client") as configured:
            assert not configured.follow_redirects
        return OpenAI(http_client=httpx2.Client(transport=httpx2.MockTransport(transport)), **kwargs)

    with patch.object(tc, "OpenAI", side_effect=offline), \
            patch.object(tc, "read_field_constraints", wraps=tc.read_field_constraints) as lookup:
        yield requests, replies, lookup


def post(original=None, **options):
    request = {"original": original or order(), "confirm_cloud": True, **options}
    reply = client.post(PATH, json=request)
    assert reply.status_code == 200, reply.text[:150]
    return reply.json()


def test_two_requests_one_scoped_lookup_one_paired_result(fake):
    requests, _, lookup = fake
    data = post()
    assert data["suggestions"][0]["candidate"] == "789654"
    assert data["suggestions"][0]["action"] == "confirm_candidate"
    result = data["tool"]
    assert result["status"] == "completed" and result["error_index"] == 1
    assert result["model_requests"] == len(requests) == 2
    assert result["tool_calls"] == lookup.call_count == 1
    assert result["usage"] == {"prompt_tokens": 100, "completion_tokens": 20}
    assert "整数" in result["answer"] and result["paired"]
    assert "call_xyz" not in json.dumps(data)
    first, second = requests
    assert first["tool_choice"]["function"]["name"] == TOOL
    assert first["tools"][0]["function"]["parameters"]["additionalProperties"] is False
    assert "integer" not in first["messages"][1]["content"]
    assert second["tool_choice"] == "none"
    assert first["messages"] == second["messages"][:-2]
    assistant, tool = second["messages"][-2:]
    assert assistant["role"] == "assistant" and tool["role"] == "tool"
    assert assistant["tool_calls"][0]["id"] == tool["tool_call_id"] == "call_xyz"
    assert json.loads(tool["content"]) == {
        "location": "path", "error_index": 1, "constraints": {"type": "integer"},
        "candidate_source": "same_name_query"}
    for secret in ["order_id", "/orders", "789654", "hidden-value", "unit-test-key"]:
        assert secret not in json.dumps(requests)


@pytest.mark.parametrize("bad", [
    response(), response(call(name="other_tool")), response(call(tag="")),
    response(call(), call()), response(call(), call(tag="call2")), response(call(), finish="length"),
    *(response(call(s)) for s in ['{}', 'not-json', '[]', '{"error_index":1,"url":"file"}',
                                 '{"error_index":1,"error_index":1}', '{"error_index":"1"}',
                                 '{"error_index":true}', '{"error_index":0}', '{"error_index":2}']),
])
def test_reject_before_any_local_execution(fake, bad):
    requests, replies, lookup = fake
    replies[0] = bad
    result = post()
    assert result["tool"]["status"] == "fallback" and result["tool"]["reason"]
    assert result["suggestions"][0]["candidate"] == "789654"
    assert len(requests) == 1 and lookup.call_count == 0


@pytest.mark.parametrize("index,bad", [
    (0, "timeout"), (0, 429), (1, 500), (1, "timeout"), (1, response(call())),
    (1, response(text=" ")), (1, response(text="半句话", finish="length")),
])
def test_no_retry_or_second_lookup_and_no_provider_error_leak(fake, index, bad):
    requests, replies, lookup = fake
    replies[index] = bad
    result = post()
    assert result["tool"]["status"] == "fallback" and "DO_NOT_LEAK" not in str(result)
    assert len(requests) == index + 1 and lookup.call_count == index
    assert result["suggestions"][0]["candidate"] == "789654"


def test_local_by_default_no_schema_or_no_key(fake, monkeypatch):
    requests, _, lookup = fake
    assert post(confirm_cloud=False)["tool"]["status"] == "local"
    assert client.post(PATH, json={"original": order()}).json()["tool"]["status"] == "local"
    assert client.post(PATH, json={"original": order(), "confirm_cloud": 1}).status_code == 422
    assert post({"detail": order()["detail"], "use_model": True})["tool"]["status"] == "local"
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert post()["tool"]["status"] == "fallback"
    assert not requests and not lookup.called


def test_only_eligible_fields_keep_their_original_number(fake):
    requests, replies, lookup = fake
    original = order()
    original["detail"].insert(0, {"loc": ["query", "token"], "type": "missing"})
    replies[0] = response(call('{"error_index":2}'))
    result = post(original)
    assert result["tool"]["error_index"] == 2
    assert json.loads(requests[0]["messages"][1]["content"]) == [
        {"error_index": 2, "location": "path", "error_type": "int_parsing"}]
    replies.append(response(call()))
    assert post(original)["tool"]["status"] == "fallback"
    assert lookup.call_count == 1


def test_only_safe_evidence_can_leave_the_workbench(fake):
    requests, _, lookup = fake
    items = [
        {"state": "hidden", "constraints": {"type": "integer"}},
        {"state": "found", "constraints": {"type": "text from project", "maxLength": "secret",
                                           "description": "private", "minimum": True}},
    ]
    assert tc.explain_with_tool(items, tc.LookupConsent(confirm_cloud=True))["status"] == "local"
    assert not requests and not lookup.called


def test_numeric_bounds_and_unknown_error_types(fake):
    requests, _, lookup = fake
    original = order()
    original.update(detail=[{"loc": ["query", "size"], "type": "project_private_type"}],
                    query={"size": "9000"})
    result = post(original)["tool"]
    assert result["status"] == "completed" and lookup.call_count == 1
    assert result["constraints"] == {"type": "integer", "minimum": 1, "maximum": 100}
    assert "project_private_type" not in str(requests)
    assert json.loads(requests[0]["messages"][1]["content"])[0]["error_type"] == "unknown"


def test_plugin_bound_to_current_session_project_and_event(fake, tmp_path):
    requests, replies, lookup = fake
    local = FastAPI()
    inbox = PluginInbox(8765, Pairings(tmp_path / "pairs.json"))
    local.include_router(inbox.router)
    entry = Diagnostic(method="POST", route="/orders/{order_id}", errors=[FieldError(
        loc=["path", "order_id"], type="int_parsing", value="abc",
        query_candidate="789654", constraints={"type": "integer"})])
    inbox.record("demo", entry)
    url = "/ask/plugin/projects/demo/recent/" + entry.diagnostic_id + "/tool"
    body = {"confirm_cloud": True}
    with TestClient(local, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 4134),
                    headers={"X-Assistant-UI": "1"}) as c:
        assert c.post(url, json=body).status_code == 403
        c.headers["X-Assistant-Session"] = c.get("/ask/plugin/session").json()["session"]
        assert c.post(url.replace("/demo/", "/other/"), json=body).status_code == 404
        assert c.post(url, json=dict(body, project="other")).status_code == 422
        assert c.post(url, json={}).json()["tool"]["status"] == "local"
        assert not requests
        result = c.post(url, json=body).json()
        assert result["tool"]["status"] == "completed" and lookup.call_count == 1
        assert entry.diagnostic_id not in str(requests) and "789654" not in str(requests)

        def expire():
            inbox._records.clear()
            return response(call())

        replies.append(expire)
        assert c.post(url, json=body).status_code == 404
        assert len(requests) == 3 and lookup.call_count == 1
