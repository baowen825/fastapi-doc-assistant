"""No credentials or external network needed for these requests."""
from copy import deepcopy
import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from eval_fixtures import api, GOOD
from main import app


client = TestClient(app)
PATH_ERROR = {"type": "int_parsing", "loc": ["path", "order_id"], "input": "abc"}


def offline(question, **extra):
    return client.post("/ask/rag", json={
        "question": question, "use_error_hints": True, "local_only": True, **extra
    })


def test_long_inputs_keep_every_field_and_never_call_an_llm():
    raw = json.dumps({"detail": [
        {**PATH_ERROR, "input": "Z" * 40000},
        {"type": "int_parsing", "loc": ["body", "items", 8, "count"]},
    ]})
    with patch("main.complete_answer", return_value={"answer": "unexpected"}) as remote:
        response = offline(raw, budget=1000)
    remote.assert_not_called()
    data = response.json()
    assert response.status_code == 200 and data["route"] == "rules"
    assert len(data["diagnostics"]) == 2 and len(data["sources"]) == 1
    assert data["context"]["compacted"] and data["context"]["estimated_tokens"] <= 1000
    assert data["timing_ms"]["generation"] == 0
    assert "ZZZZ" not in response.text


def test_context_uses_rules_before_long_overlapping_documents():
    from context_budget import prepare_context
    from retrieval import rule_evidence
    from ranking import document

    d = document({"title":"Doc", "source_url":"https://example.org/body",
                  "text":"## Topic { #topic }\n" + "无需重复" * 5000})
    rule = rule_evidence("int_parsing")
    messages, sources, stats = prepare_context("解释输入", [], [d, d, rule], budget=900)
    assert [s["number"] for s in sources] == [1, 2]
    assert sources[0]["section"] == "int_parsing"
    assert stats["duplicates"] == 1 and stats["truncated"] == 1
    assert stats["estimated_tokens"] <= 900 and rule.content in messages[1]["content"]
    assert "[2] Doc" in messages[1]["content"]


def test_huge_lists_are_rejected_instead_of_silently_losing_fields():
    raw = json.dumps({"detail": [{**PATH_ERROR, "loc": ["body", n, "id"]} for n in range(500)]})
    with patch("main.complete_answer", return_value={"answer":"x"}) as model:
        response = offline(raw, budget=800)
    assert response.status_code == 422 and "预算" in response.text
    model.assert_not_called()


def test_api_usage_is_distinct_from_the_local_estimate():
    with patch("main.OpenAI") as model:
        out = model.return_value.__enter__.return_value.chat.completions.create.return_value
        out.choices[0].message.content = "ok"
        out.usage.prompt_tokens, out.usage.completion_tokens = 301, 77
        response = client.post("/ask/rag", json={"question":"int_parsing", "use_error_hints":True})
    result = response.json()
    assert result["usage"] == {"prompt_tokens":301,"completion_tokens":77}
    assert 0 < result["context"]["estimated_tokens"] <= result["context"]["budget"]


def contract(path="/orders/123", method="POST"):
    return {"document": deepcopy(api.openapi()), "path":path, "method":method}


def check(spec, **request):
    return client.post("/ask/check", json={"contract":spec, "request":request})


def test_real_openapi_nested_fields_parameters_and_validation():
    invalid = check(contract("/orders/abc"), query={"size":"0", "page":"2"},
                    body={**GOOD, "buyer":{}, "category":"other", "code":"x"})
    assert invalid.status_code == 200
    data = invalid.json()
    assert data["endpoint"] == "POST /orders/{order_id}"
    assert data["status"] == "invalid"
    assert {issue["field"] for issue in data["issues"]} == {
        "path.order_id", "query.size", "body.buyer.email", "body.category", "body.code"}
    assert check(contract(), query={"page":"1"}, body=GOOD).json()["status"] == "passed"
    assert check(contract(), body=GOOD).json()["issues"][0]["field"] == "query.page"


def test_operation_selection_and_safety():
    for bad in (contract(method="GET"), contract("/nope"), contract("https://example.org/orders/1")):
        assert check(bad).status_code == 422
    spec = contract()
    spec["document"]["components"]["schemas"]["Order"] = {"$ref":"https://example.org/secret"}
    assert check(spec).status_code == 422
    spec["document"]["components"]["schemas"]["Order"] = {"$ref":"#/components/schemas/Order"}
    assert check(spec).status_code == 422


def test_contract_used_in_rag_only_sends_matching_constraints():
    spec = contract()
    spec["document"]["paths"]["/private"] = {"get":{"description":"NEVER_SEND"}}
    spec["document"]["components"]["schemas"]["Order"]["example"] = "PRIVATE_EXAMPLE"
    with patch("main.complete_answer", return_value={"answer":"ok"}) as model:
        response = client.post("/ask/rag", json={
            "question": json.dumps({"detail":[PATH_ERROR]}),
            "contract":spec, "use_error_hints":True})
    assert response.status_code == 200
    prompt = model.call_args.args[0][1]["content"]
    assert "/orders/{order_id}" in prompt and "integer" in prompt and "minLength" in prompt
    assert "PRIVATE_EXAMPLE" not in prompt and "NEVER_SEND" not in prompt


def test_demo_replays_real_order_request_and_retains_failed_repair():
    with patch("main.complete_answer", return_value={"answer":"unexpected"}) as model:
        response = client.get("/ask/demo")
    assert response.status_code == 200
    stages = response.json()["stages"]
    assert [r["status"] for r in stages] == [422,422,200]
    assert [len(r["errors"]) for r in stages] == [4,1,0]
    assert [r["static"]["status"] for r in stages] == ["invalid","invalid","passed"]
    assert all(e["source"].startswith("https://docs.pydantic.dev/") for e in stages[0]["errors"])
    assert stages[1]["errors"][0]["field"] == "path.order_id"
    assert "order_id=123" in stages[1]["url"]
    assert stages[-1]["response"] == {"ok":True}
    model.assert_not_called()


def test_demo_user_edits_trigger_real_validation_and_restrict_destination():
    fixed = dict(order_id="43", price="2.5", size="3", code="XYZ")
    assert client.post("/ask/demo", json=fixed).json()["status"] == 200
    broken = client.post("/ask/demo", json={**fixed,"size":"101"}).json()
    assert broken["status"] == 422 and broken["errors"][0]["field"] == "query.size"
    for change in ({"order_id":"../other"}, {"url":"https://example.org/"}):
        assert client.post("/ask/demo", json={**fixed,**change}).status_code == 422


def test_budget_reserves_room_for_lower_ranked_sources():
    from context_budget import prepare_context
    from ranking import document
    docs = [document({"title":"API", "source_url":"https://example.org/",
                      "text":f"## Topic {i} {{ #topic-{i} }}\n" + chr(65+i)*9000})
            for i in range(3)]
    messages, sources, stats = prepare_context("Explain the rules", [], docs, budget=1000)
    assert stats["estimated_tokens"] <= 1000
    assert [s["number"] for s in sources] == [1, 2, 3]
    assert all(len(s["excerpt"]) >= 100 for s in sources)
    assert all(s["excerpt"] in messages[1]["content"] for s in sources)


def test_required_nullable_and_unsupported_criteria_do_not_claim_full_success():
    spec = contract()
    schema = spec["document"]["components"]["schemas"]["Order"]
    schema["properties"]["code"] = {"anyOf":[{"type":"string"},{"type":"null"}]}
    request = {**GOOD, "code":None}
    assert check(spec,query={"page":1},body=request).json()["status"] == "passed"
    del request["code"]
    assert check(spec,query={"page":1},body=request).json()["issues"][0]["field"] == "body.code"
    schema["properties"]["code"] = {"type":"string","pattern":"[a-z]+"}
    result = check(spec,query={"page":1},body=GOOD).json()
    assert result["status"] == "partial" and "pattern" in result["skipped"]


def test_static_route_takes_precedence_and_headers_ignore_case():
    spec = contract("/orders/current")
    spec["document"]["paths"]["/orders/current"] = {"post":{"parameters":[
        {"name":"X-Mode","in":"header","required":True,"schema":{"enum":["on"]}}
    ]}}
    assert check(spec,headers={"x-mode":"on"}).json()["status"] == "passed"
    assert check(spec,headers={}).json()["issues"][0]["field"] == "header.X-Mode"


def test_context_does_not_send_nested_credentials_in_standard_errors():
    question = json.dumps({"detail":[{**PATH_ERROR,"input":{"cookie":"NEVER_LOG","password":"DO_NOT_SEND"}}]})
    with patch("main.complete_answer",return_value={"answer":"ok"}) as model:
        client.post("/ask/rag", json={"question":question,"use_error_hints":True})
    prompt = model.call_args.args[0][1]["content"]
    assert "NEVER_LOG" not in prompt and "DO_NOT_SEND" not in prompt and "path.order_id" in prompt


def test_static_evaluation_keeps_disagreements_visible():
    from eval_contracts import evaluate
    result = evaluate()
    assert result["groups"]["existing"]["count"] == 18
    assert result["groups"]["new"]["count"] == 12
    assert len(set(item["case"] for item in result["cases"])) == 30
    assert all(item["fastapi"] in (200,422) for item in result["cases"])
    assert all(item["same_fields"] == (item["static_fields"] == item["fastapi_fields"])
               for item in result["cases"])


def test_unknown_model_failure_is_safe_and_retryable():
    from openai import OpenAIError
    with patch("main.OpenAI", side_effect=OpenAIError("SECRET_CONFIG")):
        response = client.post("/ask/rag", json={"question":"int_parsing","use_error_hints":True})
    assert response.status_code == 502 and "SECRET_CONFIG" not in response.text
    assert "本地" in response.json()["detail"]


def test_extra_fields_locate_the_exact_key_not_parent_object():
    sample = {**GOOD, "gift":"YES", "discount": 2}
    data = check(contract(), query={"page":"1"}, body=sample).json()
    assert {issue["field"] for issue in data["issues"]} == {"body.gift","body.discount"}
