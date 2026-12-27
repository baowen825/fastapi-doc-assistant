"""V2.5.3 wire tests. No API access or project database required."""
from copy import deepcopy
import json
from threading import BoundedSemaphore, Event, Thread
from unittest.mock import patch

import httpx2
from fastapi.testclient import TestClient
from openai import OpenAI
import pytest

import multi_tools as loop
from context_budget import estimate
from main import app
from order_example import api
from test_plugin_inbox import make_app, packet, ui
from fastapi_assistant.pairing import Pairings
from tool_protocol import FIELD, SEARCH

URL = "/ask/repair/tools"
client = TestClient(app)
YES = {"confirm_cloud": True}


def order():
    return {"method": "POST", "path": "/orders/abc", "query": {"order_id": "789654"},
            "body": {"secret": "CANARY"}, "document": deepcopy(api.openapi()),
            "detail": [{"loc": ["path", "order_id"], "type": "int_parsing"}], "use_model": True}


def call(name=FIELD, index=1, tag="call-a", args=None):
    return {"type": "function", "id": tag, "function": {
        "name": name, "arguments": args if args is not None else json.dumps({"error_index": index})}}


def batch(*calls):
    return {"tool_calls": list(calls), "content": "CANARY_ASSISTANT"}


def final(steps=(1,)):
    return {"content": json.dumps({"route": "explain", "steps": steps})}


def clarify(need, index=1):
    return {"content": json.dumps({"route": "clarify", "error_index": index, "need": need})}


@pytest.fixture(autouse=True)
def wire(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "CANARY_KEY")
    sent, replies = [], []

    def transport(request):
        sent.append(json.loads(request.content))
        reply = replies.pop(0)
        if callable(reply):
            reply = reply()
        if isinstance(reply, int):
            return httpx2.Response(reply, json={"error": {"message": "CANARY_UPSTREAM"}})
        if reply == "timeout":
            raise httpx2.ReadTimeout("CANARY_TIMEOUT", request=request)
        reason = reply.pop("finish", "tool_calls" if reply.get("tool_calls") else "stop")
        count = reply.pop("choice_count", 1)
        return httpx2.Response(200, json={
            "id": "reply", "model": "deepseek-flash", "created": 100, "object": "chat.completion",
            "choices": [{"index": i, "finish_reason": reason, "message": {"role": "assistant", **reply}}
                        for i in range(count)]})

    def offline(**kwargs):
        with kwargs.pop("http_client") as configured:
            assert not configured.follow_redirects
        assert kwargs["max_retries"] == 0
        timeout = kwargs["timeout"]
        assert isinstance(timeout, httpx2.Timeout)
        assert all(0 < t <= 8 for t in timeout.as_dict().values())
        return OpenAI(http_client=httpx2.Client(transport=httpx2.MockTransport(transport)), **kwargs)

    monkeypatch.setattr(loop, "OpenAI", offline)
    with patch("main.OpenAI", side_effect=AssertionError("unexpected generation")) as old:
        yield sent, replies
        old.assert_not_called()


def post(original=None, **extra):
    response = client.post(URL, json={**YES, "original": original or order(), **extra})
    assert response.status_code == 200, response.text[:120]
    return response.json()


def test_roundtrip_two_tools_and_only_safe_objects(wire):
    sent, replies = wire
    data = order()
    data["document"]["info"]["description"] = "CANARY_PRIVATE"
    data["detail"].insert(0, {"loc": ["query", "customer_ssn"], "type": "missing"})
    replies.extend([batch(call(index=2)), batch(call(SEARCH, 2, "call-b")), final([1, 2])])
    result = post(data)
    assert result["route"] == "explain" and "[2.1]" in result["answer"]
    assert result["tool"]["status"] == "completed"
    assert "detail_code" not in result["tool"]
    assert result["suggestions"][1]["candidate"] == "789654"
    assert [s["tool_choice"] for s in sent] == ["auto", "auto", "none"]
    assert all("parallel_tool_calls" not in s for s in sent)
    system = sent[0]["messages"][0]["content"]
    assert "禁止并行" in system and "恰好 1 个" in system and "第 0 步不得输出 explain" in system
    assert '"need":"contract"' not in system
    assert result["tool"]["tool_calls"] == 2 and result["tool"]["model_requests"] == 3
    assert all(step["paired"] for step in result["tool"]["steps"])
    assert {t["function"]["name"] for t in sent[0]["tools"]} == {FIELD, SEARCH}
    assert sent[1]["tools"][0]["function"]["name"] == SEARCH
    assert len(sent[1]["tools"]) == 1
    for t in sent[0]["tools"]:
        params = t["function"]["parameters"]
        assert params["additionalProperties"] is False
        assert params["properties"]["error_index"]["enum"] == [2]
    for i, tag in enumerate(("call-a", "call-b")):
        assert sent[i]["messages"] == sent[i+1]["messages"][:-2]
        assistant, tool = sent[i+1]["messages"][-2:]
        assert assistant["content"] is None
        assert assistant["tool_calls"][0]["id"] == tool["tool_call_id"] == tag
        assert tag not in str(result)
    assert json.loads(sent[-1]["messages"][-1]["content"]) == {
        "error_index": 2, "status": "ok", "items": [{"ref": 1, "kind": "error_rule", "fact": "int_parsing"}]}
    for private in ("CANARY", "customer_ssn", "order_id", "789654", "/orders", "abc", "http",
                    "lookup_verified_cases", "allow_history", "allowed_needs"):
        assert private not in json.dumps(sent)


def test_combinations_not_just_names_and_step_scoped_refs(wire):
    sent, replies = wire
    raw = {"detail": [{"loc": ["query", key], "type": "int_parsing"} for key in ("a", "b", "c")]}
    replies.extend([batch(call(SEARCH)), batch(call(SEARCH, 2, "b")), final([1, 2])])
    data = post(raw)
    assert "[1.1]" in data["answer"] and "[2.1]" in data["answer"]
    assert sent[1]["tools"][0]["function"]["parameters"]["properties"]["error_index"]["enum"] == [2, 3]
    assert sent[2]["tool_choice"] == "none"


def test_last_possible_pair_forces_none_and_early_explain(wire):
    sent, replies = wire
    replies.extend([batch(call(SEARCH)), final(), batch(call()), final()])
    assert post({"detail": order()["detail"]})["route"] == "explain"
    assert sent[1]["tool_choice"] == "none"
    assert post()["route"] == "explain"
    assert sent[3]["tool_choice"] == "auto"


def test_local_unknown_absent_and_contradiction(wire, monkeypatch):
    sent, _ = wire
    assert post(confirm_cloud=False)["tool"]["status"] == "local"
    original = {"detail": [{"loc": ["query", "page"], "type": "missing"}], "query": {}}
    assert post(original)["route"] == "clarify"
    original["query"] = {"page": "1"}
    assert post(original)["tool"]["status"] == "local"
    original["detail"][0]["type"] = "json_invalid"
    assert post(original)["tool"]["status"] == "local"
    original["detail"][0]["loc"][1] = "otp_code"
    assert post(original)["tool"]["status"] == "local"
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert post()["tool"]["reason"] == "missing_key"
    assert not sent


def test_clarification_must_be_precomputed_and_query_omission_retained(wire):
    sent, replies = wire
    replies.extend([clarify("contract"), clarify("business_value"), clarify("contract")])
    raw = {"detail": [{"loc": ["query", "page"], "type": "missing"}]}
    data = post(raw)
    assert data["route"] == "clarify" and "OpenAPI" in data["answer"]
    assert data["suggestions"][0]["state"] == "unknown"
    assert post(raw)["tool"]["status"] == "fallback"
    assert post()["tool"]["status"] == "fallback"
    assert len(sent) == 3


@pytest.mark.parametrize("raw", [
    '{"confirm_cloud":true,"confirm_cloud":false,"original":{}}',
    '{"confirm_cloud":true,"original":{"detail":[{"type":"missing","type":"missing","loc":["body"]}]}}',
    *['{"original":{"detail":[{"loc":["query"],"type":"missing"}],"body":' + bad + '}}'
      for bad in ("NaN", "Infinity", "-Infinity", "1e999")],
    '{"confirm_cloud":true,"original":{},"allow_history":true}',
])
def test_strict_http(wire, raw):
    response = client.post(URL, content=raw, headers={"content-type": "application/json"})
    assert response.status_code == 422 and "input" not in response.text and not wire[0]


def test_body_limits_with_and_without_content_length(wire, inbox_context):
    session, path, _, _ = inbox_context
    headers = {"Content-Type": "application/json"}
    for api_client, url, data, limit in ((session, path, {}, 1024),
                                         (client, URL, {"original": order()}, 2 * 1024 * 1024)):
        raw = json.dumps(data).encode().ljust(limit)
        assert api_client.post(url, content=raw, headers=headers).status_code == 200
        for body in (raw + b" ", iter((raw, b" "))):
            assert api_client.post(url, content=body, headers=headers).status_code == 413
    assert not wire[0]


def test_stop_with_valid_clarification_and_tool_call_is_rejected(wire):
    sent, replies = wire
    replies.append({**batch(call(SEARCH)), **clarify("contract"), "finish": "stop"})
    data = post({"detail": order()["detail"]})
    assert data["tool"]["status"] == "fallback" and data["tool"]["tool_calls"] == 0
    assert data["tool"]["detail_code"] == "protocol_terminal"
    assert len(sent) == 1


@pytest.mark.parametrize("reply, code", [
    (batch(call(), call(SEARCH, 2, "CANARY_ID")), "protocol_batch"),
    ({"finish": "tool_calls", "tool_calls": []}, "protocol_batch"),
    (batch(call(tag="CANARY ID")), "protocol_id"),
    (batch(call(args='{"error_index":1,"error_index":2}')), "protocol_args"),
    (batch(call(args='{"error_index":NaN}')), "protocol_args"),
    (batch(call(index=True)), "protocol_args"),
    (batch(call("CANARY_TOOL")), "protocol_scope"),
    ({"content": "CANARY_TEXT"}, "protocol_terminal"),
    ({"content": '{"route":"explain","steps":[true]}'}, "protocol_terminal"),
    (clarify("contract"), "protocol_need"),
    (final(), "protocol_ref"),
    ({**batch(call()), "finish": "length"}, "protocol_finish"),
    ({"choice_count": 0}, "protocol_shape"),
    ({"choice_count": 2}, "protocol_shape"),
])
def test_protocol_details_are_fixed_codes_only(wire, reply, code):
    sent, replies = wire
    original = order()
    original["body"]["code"] = 123
    original["detail"].append({"loc": ["body", "code"], "type": "string_type"})
    replies.append(reply)
    with patch("multi_tools.execute") as execute:
        trace = post(original)["tool"]
    assert trace["status"] == "fallback" and trace["reason"] == "protocol"
    assert trace["detail_code"] == code and "CANARY" not in str(trace)
    assert len(sent) == 1 and trace["tool_calls"] == 0
    assert [t["function"]["parameters"]["properties"]["error_index"]["enum"]
            for t in sent[0]["tools"]] == [[1, 2], [1, 2]]
    execute.assert_not_called()


@pytest.mark.parametrize("bad", [
    batch(call(), call(tag="b")), batch(call(), call()), batch(call("lookup_verified_cases")),
    batch(call(index=2)), batch(call(index=True)), batch(call(index=1.0)),
    *(batch(call(tag=s)) for s in ("", " ", "a b", "a\n", "a" * 257, "编号", "\x7f")),
    *(batch(call(args=s)) for s in ('{"error_index":1,"error_index":1}', '{"error_index":"1"}',
                                    '{"error_index":NaN}', '{"error_index":1,"url":"CANARY"}', '[]')),
    final(), clarify("business_value"), clarify("contract", 2),
    {"content": '{"route":"explain","route":"clarify","error_index":1,"need":"detail"}'},
    {"content": '{"route":"explain","steps":[Infinity]}'}, {"content": "CANARY"},
    {**batch(call()), "finish": "stop"}, {**batch(call()), "finish": "length"},
    "timeout", 500, 429,
])
def test_invalid_first_round_rejects_whole_batch(wire, bad):
    sent, replies = wire
    replies.append(bad)
    with patch("multi_tools.execute") as execute:
        result = post()["tool"]
    assert result["status"] == "fallback" and "CANARY" not in str(result)
    assert ("detail_code" in result) == (result["reason"] == "protocol")
    assert len(sent) == 1 and result["tool_calls"] == 0
    execute.assert_not_called()


@pytest.mark.parametrize("bad", [
    batch(call(SEARCH)), batch(call(tag="new", args='{ "error_index" : 1 }')),
    final([0]), final([1, 1]), final([2]), final([]), final([True]), final([1.0]),
    {"content": '{"route":"explain","steps":[1],"text":"CANARY"}'},
    {"content": '{"route":"explain","steps":[1],"steps":[1]}'},
    {**final(), "finish": "length"}, "timeout", 503,
])
def test_invalid_after_first_tool_never_retries(wire, bad):
    sent, replies = wire
    replies.extend([batch(call()), bad])
    result = post()["tool"]
    assert result["status"] == "fallback" and result["tool_calls"] == 1
    assert len(sent) == 2 and "CANARY" not in str(result)


def test_third_call_forbidden_and_empty_step_not_citable(wire, monkeypatch):
    sent, replies = wire
    replies.extend([batch(call()), batch(call(SEARCH, tag="b")), batch(call(tag="c"))])
    data = post()["tool"]
    assert data["status"] == "fallback" and data["tool_calls"] == 2 and len(sent) == 3
    assert data["detail_code"] == "protocol_terminal"
    monkeypatch.setattr(loop, "execute", lambda *_: {"error_index": 1, "status": "empty", "items": []})
    replies.extend([batch(call(SEARCH)), final()])
    empty = post()["tool"]
    assert empty["status"] == "fallback" and empty["detail_code"] == "protocol_ref"


def test_tool_error_no_followup(wire):
    sent, replies = wire
    replies.append(batch(call()))
    with patch("multi_tools.execute", side_effect=RuntimeError("CANARY")):
        data = post()["tool"]
    assert len(sent) == 1 and data["status"] == "fallback" and "CANARY" not in str(data)


def test_saturated_workers_fall_back_without_starting_a_thread(wire, monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(loop, "_WORKER_SLOTS", slots)
    with slots, patch("multi_tools.Thread") as thread:
        result = post()["tool"]
    thread.assert_not_called()
    assert result["status"] == "fallback" and result["reason"] == "unavailable"
    assert result["model_requests"] == 0 and not wire[0]


@pytest.mark.parametrize("stage", ["model", "tool"])
def test_ignores_late_results_without_waiting_for_worker_exit(wire, monkeypatch, stage):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(loop, "_WORKER_SLOTS", slots)
    sent, replies = wire
    release, done = Event(), Event()

    def delay(*_):
        release.wait(3)
        done.set()
        return batch(call())

    if stage == "model":
        monkeypatch.setattr(loop, "MODEL_SECONDS", .25)
        replies.append(delay)
    else:
        monkeypatch.setattr(loop, "TOOL_SECONDS", .1)
        monkeypatch.setattr(loop, "execute", delay)
        replies.append(batch(call()))
    try:
        data = post()["tool"]
        assert data["reason"] == "timeout" and not done.is_set()
        assert not slots.acquire(blocking=False)
    finally:
        release.set()
    assert done.wait(1) and len(sent) == 1
    assert slots.acquire(timeout=1)
    slots.release()


def test_deadline_and_budget_prevent_transmission(wire, monkeypatch):
    monkeypatch.setattr(loop, "TOTAL_SECONDS", 0)
    assert post()["tool"]["reason"] == "timeout"
    monkeypatch.setattr(loop, "TOTAL_SECONDS", 20)
    monkeypatch.setattr(loop, "BUDGET", 260)
    trace = post()["tool"]
    assert trace["reason"] == "budget" and "detail_code" not in trace
    assert not wire[0]


def test_real_budget_keeps_chinese_system_prompt_and_pair(wire):
    sent, replies = wire
    data = order()
    data["detail"] *= 20
    replies.extend([batch(call(tag="-" * 256)), final()])
    assert post(data)["tool"]["status"] == "completed"
    payload = {k: sent[1][k] for k in ("messages", "tools", "tool_choice")}
    overhead = 4 * len(payload["messages"]) + 256
    assert "只读排障" in payload["messages"][0]["content"]
    assert estimate(loop.encode(payload)) + overhead <= 3000
    assert estimate(json.dumps(payload, ensure_ascii=True, separators=(",", ":"))) + overhead > 3000


def test_budget_counts_envelope_and_trims_before_append(monkeypatch):
    history = [{"role": "user", "content": "中文"}]
    raw = {"error_index": 1, "status": "ok", "items": [
        {"kind": "official_doc", "fact": "body_required", "ref": 1},
        {"kind": "error_rule", "fact": "missing", "ref": 2}]}
    texts = []

    def size(text):
        texts.append(text)
        return 3000 if "body_required" in text else 500

    monkeypatch.setattr(loop, "estimate", size)
    messages, result = loop._pair(history, call(), raw, {(SEARCH, 1)}, 1)
    assert result["items"] == [{"kind": "error_rule", "fact": "missing", "ref": 1}]
    assert len(history) == 1 and len(raw["items"]) == 2 and len(messages) == 3
    assert all(key in texts[-1] for key in ("中文", "tool_call_id", "arguments", "tools", "tool_choice", "role"))


@pytest.fixture
def inbox_context(tmp_path):
    pairs = Pairings(tmp_path / "pairs.json")
    pairs.add("shop", 8765)
    local, inbox = make_app(pairs)
    event = packet()
    inbox.record("shop", event)
    path = "/ask/plugin/projects/shop/recent/" + event.diagnostic_id + "/tools"
    with ui(local) as session:
        yield session, path, inbox, event


def test_plugin_isolation_session_and_malformed_payload(wire, inbox_context):
    session, path, inbox, event = inbox_context
    assert client.post(path, json=YES).status_code == 404
    assert session.post(path, json={**YES, "allow_history": True}).status_code == 422
    for raw in ('{"confirm_cloud":true,"confirm_cloud":false}', '{"confirm_cloud":NaN}'):
        assert session.post(path, content=raw, headers={"Content-Type": "application/json"}).status_code == 422
    assert session.post(path, json={}).json()["tool"]["status"] == "local"
    assert session.post(path, json=YES, headers={"X-Assistant-Session": "wrong"}).status_code == 403
    inbox.pairs.path.write_text("CANARY", encoding="utf8")
    response = session.post(path, json=YES)
    assert response.status_code == 404 and "CANARY" not in response.text
    assert not wire[0]


def test_plugin_successful_two_step_selection(wire, inbox_context):
    session, path, _, event = inbox_context
    sent, replies = wire
    replies.extend([batch(call(SEARCH)), batch(call(tag="second")), final([1, 2])])
    response = session.post(path, json=YES)
    assert response.status_code == 200
    data = response.json()
    assert data["route"] == "explain" and data["tool"]["status"] == "completed"
    assert "[1.1]" in data["answer"] and "integer" in data["answer"]
    assert data["suggestions"][0]["candidate"] == "123"
    assert len(sent) == 3 and len(sent[2]["messages"]) == 6
    for secret in (event.diagnostic_id, "shop", "/orders", "order_id", "123", "abc",
                   session.headers["X-Assistant-Session"]):
        assert secret not in json.dumps(sent)


def test_unknown_code_only_advertises_bound_field_and_never_searches(wire):
    original = order()
    original["detail"][0]["type"] = "CANARY_INTERNAL_TYPE"
    sent, replies = wire
    replies.append(batch(call(SEARCH)))
    with patch("tool_protocol.retrieve_for_error") as search:
        result = post(original)
    assert result["tool"]["status"] == "fallback" and result["tool"]["tool_calls"] == 0
    assert [tool["function"]["name"] for tool in sent[0]["tools"]] == [FIELD]
    assert json.loads(sent[0]["messages"][1]["content"]) == [
        {"error_index": 1, "location": "path", "error_type": "unknown"}]
    assert "CANARY" not in str(sent)
    search.assert_not_called()


def test_repair_endpoint_rejects_history_switch_and_hidden_index(wire):
    sent, replies = wire
    original = order()
    original["detail"].insert(0, {"loc": ["query", "otp_code"], "type": "missing"})
    response = client.post(URL, json={**YES, "original": original, "allow_history": False})
    assert response.status_code == 422 and not sent
    replies.append(batch(call(SEARCH, index=1)))
    assert post(original)["tool"]["tool_calls"] == 0
    assert len(sent) == 1 and "otp_code" not in str(sent)


def test_business_question_is_local_text_and_invalid_need_stops(wire):
    sent, replies = wire
    original = order()
    original["query"] = {}
    replies.extend([clarify("business_value"), clarify("detail")])
    response = post(original)
    assert response["route"] == "clarify" and "订单编号" in response["answer"]
    assert response["tool"]["tool_calls"] == 0
    assert post(original)["tool"]["status"] == "fallback" and len(sent) == 2


def test_simple_rule_and_malformed_contract_stay_local(wire):
    result = post({"detail": [{"loc": ["query", "page"], "type": "int_parsing"}],
                   "query": {"page": "bad"}})
    assert result["tool"]["status"] == "local"
    response = client.post(URL, json={**YES, "original": {**order(), "document": {"x": "CANARY"}}})
    assert response.status_code == 422 and "CANARY" not in response.text and not wire[0]


@pytest.mark.parametrize("checkpoint", range(1, 10))
def test_plugin_current_row_at_all_checkpoints(wire, inbox_context, checkpoint, monkeypatch):
    sent, replies = wire
    session, path, inbox, event = inbox_context
    replies.extend([batch(call()), batch(call(SEARCH, tag="b")), final([1, 2])])
    original = inbox._ui
    checks = []

    def change(request):
        checks.append(1)
        if len(checks) == checkpoint:
            inbox.clock = lambda: 10**12
        original(request)

    # The initial FastAPI dependency was bound at router construction.
    monkeypatch.setattr(inbox, "_ui", change)
    response = session.post(path, json=YES)
    assert response.status_code == 404 and event.diagnostic_id not in response.text
    assert len(sent) == (checkpoint + 1) // 3


@pytest.mark.parametrize("change", ["replace", "clear", "unpair", "corrupt", "session"])
def test_concurrent_invalidation_while_network_in_flight(inbox_context, wire, change):
    session, path, inbox, event = inbox_context
    sent, replies = wire
    done = Event()

    def invalidate():
        with inbox._lock:
            if change in ("clear", "replace"):
                inbox._records.clear()
                if change == "replace":
                    inbox.record("shop", event)
            elif change == "session":
                inbox._session = "rotated"
            elif change == "corrupt":
                inbox.pairs.path.write_text("bad", encoding="utf8")
            else:
                inbox.pairs.remove("shop", 8765)
        done.set()

    def respond():
        Thread(target=invalidate, daemon=True).start()
        assert done.wait(1)
        return batch(call())

    replies.append(respond)
    response = session.post(path, json=YES)
    assert response.status_code == (403 if change == "session" else 404)
    assert len(sent) == 1 and done.is_set()
    assert "shop" not in str(sent) and event.diagnostic_id not in str(sent)
