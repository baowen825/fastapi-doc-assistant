"""Field proposals never apply changes or submit a business request."""
from copy import deepcopy
import json
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from order_example import api

client = TestClient(app)
PATH = {"loc": ["path", "order_id"], "type": "int_parsing"}
MISSING = {"loc": ["body", "error"], "type": "missing"}


def order():
    return {"method": "POST", "path": "/orders/abc", "query": {"order_id": "123"},
            "detail": [PATH], "document": deepcopy(api.openapi())}


def plan(**data):
    response = client.post("/ask/repair", json=data)
    assert response.status_code == 200, response.text[:120]
    return response.json()


def test_misplaced_order_number_requires_confirmation_and_never_calls_a_model():
    with patch("main.complete_answer") as remote:
        data = plan(**order())
    remote.assert_not_called()
    assert data["endpoint"] == "POST /orders/{order_id}"
    item, = data["suggestions"]
    assert item["target"] == ["path", "order_id"]
    assert item["old"] == "abc" and item["candidate"] == "123"
    assert item["action"] == "confirm_candidate" and "确认" in item["instruction"]
    assert item["rule_url"].endswith("#int_parsing")
    assert item["constraints"]["type"] == "integer"


def test_request_without_values_and_missing_error_do_not_invent_business_data():
    missing, = plan(detail=[MISSING])["suggestions"]
    assert missing["action"] == "ask_user" and "报错内容" in missing["instruction"]
    assert "candidate" not in missing and missing["state"] == "unknown"
    data = plan(method="POST", path="/cases", body={"title": "接口连不上"}, detail=[MISSING])
    assert data["suggestions"][0]["state"] == "absent"
    assert data["suggestions"][0]["action"] == "ask_user"
    assert "candidate" not in data["suggestions"][0]


def test_request_and_error_disagree_or_path_cannot_be_located():
    found, = plan(body={"error": "already set"}, detail=[MISSING])["suggestions"]
    assert found["action"] == "check_request"
    data = order()
    del data["document"]
    item, = plan(**data)["suggestions"]
    assert item["state"] == "unknown" and "candidate" not in item
    assert "OpenAPI" in item["instruction"]


@pytest.mark.parametrize("other", [None, "bad", ["123", "456"], "[已隐藏]", "2/3", "-5"])
def test_no_invalid_or_ambiguous_order_suggestion(other):
    data = order()
    data["document"]["paths"]["/orders/{order_id}"]["post"]["parameters"][0]["schema"]["minimum"] = 1
    data["query"] = {} if other is None else {"order_id": other}
    item, = plan(**data)["suggestions"]
    assert item["action"] == "ask_user"
    assert "candidate" not in item


def test_nested_array_preserves_old_type_and_other_errors():
    fields = [{"loc": ["body","lines",0,"text"],"type":"string_type"},
              {"loc": ["query","size"],"type":"less_than_equal"}]
    result = plan(body={"lines":[{"text":8000}]}, query={"size":"101"}, detail=fields)
    first, second = result["suggestions"]
    assert first["target"] == fields[0]["loc"] and first["old"] == 8000
    assert first["candidate"] == "8000" and first["action"] == "confirm_candidate"
    assert second["old"] == "101" and second["action"] == "ask_user"
    assert "candidate" not in second


def test_contract_minimum_length_rejects_a_simple_conversion():
    data = order()
    data.update(body={"code": 1}, detail=[{"loc":["body","code"],"type":"string_type"}])
    item, = plan(**data)["suggestions"]
    assert item["constraints"]["minLength"] == 3
    assert "candidate" not in item


def test_model_selects_by_index_without_receiving_values_or_whole_spec():
    data = order()
    data["path"] = "/orders/PRIVATE_PATH"
    data["body"] = {"description":"PRIVATE_BODY"}
    data["query"]["order_id"] = "8675309"
    data["document"]["info"]["description"] = "PRIVATE_SCHEMA"
    with patch("main.complete_answer", return_value={"answer":json.dumps({
        "suggestions":[{"index":0,"action":"ask_user"}]})}) as remote:
        result = plan(**data, use_model=True)
    assert result["mode"] == "model"
    assert result["suggestions"][0]["action"] == "ask_user"
    assert "candidate" not in result["suggestions"][0]
    prompt = str(remote.call_args)
    assert "PRIVATE" not in prompt and "8675309" not in prompt
    assert "int_parsing" in prompt and "integer" in prompt


@pytest.mark.parametrize("bad", [
    "not json", '{"suggestions":[]}',
    '{"suggestions":[{"index":0,"action":"confirm_candidate","value":"fabricated"}]}',
    '{"suggestions":[{"index":0,"action":"confirm_candidate"}]}',
    '{"suggestions":[{"index":1,"action":"ask_user"}]}',
])
def test_malformed_or_ungrounded_model_suggestions_fall_back_to_local(bad):
    with patch("main.complete_answer", return_value={"answer":bad}):
        result = plan(detail=[MISSING], use_model=True)
    assert result["mode"] == "fallback" and result["warning"]
    assert result["suggestions"][0]["action"] == "ask_user"
    assert "candidate" not in result["suggestions"][0]


def test_model_timeout_preserves_local_results():
    with patch("main.complete_answer",side_effect=HTTPException(504, "timeout")):
        result = plan(**order(), use_model=True)
    assert result["mode"] == "fallback" and result["suggestions"][0]["old"] == "abc"


def test_private_fields_and_unrelated_values_are_never_echoed():
    data = plan(body={"password":"PRIVATE","other":"PRIVATE"},detail=[
        {"loc":["body","password"],"type":"string_type"}])
    assert "PRIVATE" not in str(data)
    assert data["suggestions"][0]["state"] == "hidden"


def test_invalid_shape_and_unusable_contract_are_rejected_before_remote_call():
    with patch("main.complete_answer") as remote:
        for bad in ({"detail":[]}, {"detail":[{**PATH, "input":"raw"}]},
                    {"detail":[{"loc":["header","authorization"],"type":"missing"}]},
                    {**order(),"path":"https://example.org/orders/1"},
                    {**order(),"path":"/not-found"}, {**order(),"method":"DELETE"},
                    {"detail":[MISSING],"headers":{"cookie":"secret"}}):
            assert client.post("/ask/repair", json={**bad,"use_model":True}).status_code == 422
    remote.assert_not_called()
