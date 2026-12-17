import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import error_hints
import search_docs
from main import app

PATH = {"loc": ["path", "item_id"], "type": "int_parsing"}
BODY = {"loc": ["body", "error"], "type": "missing"}
MODEL = {
    "title": "FastAPI Request Body",
    "source_url": "https://fastapi.tiangolo.com/tutorial/body/",
    "text": "## Create your data model { #create-your-data-model }\nRequired fields",
}


def raw(*errors):
    return json.dumps({"detail": errors})


def test_two_errors_use_both_queries_regardless_of_order():
    plans = [error_hints.build_search_queries(raw(*items))
             for items in [(PATH, BODY, BODY), (BODY, PATH)]]
    assert plans[0] == plans[1]
    assert len(plans[0]) == 2
    assert any("path parameters" in query for query in plans[0])
    assert any("request body" in query for query in plans[0])


def test_retrieval_keeps_both_rules_and_deduplicates():
    with patch("search_docs.search_docs", return_value=[MODEL, MODEL]) as lookup:
        docs = search_docs.retrieve(raw(PATH, BODY, BODY), use_error_hints=True)
    assert lookup.call_count == 2
    assert len(docs) == 3
    assert len({doc["text"] for doc in docs}) == 3
    assert "int_parsing" in docs[0]["text"] + docs[1]["text"]
    assert MODEL in docs[:2]


def test_known_type_uses_exact_official_section_even_when_semantic_results_are_weak():
    question = raw({"type": "string_type", "loc": ["body", "label"]})
    with patch("search_docs.search_docs", return_value=[MODEL]):
        with patch("main.OpenAI") as api:
            choice = api.return_value.__enter__.return_value.chat.completions.create.return_value.choices[0]
            choice.message.content = "需要字符串。[1]"
            choice.finish_reason = "stop"
            response = TestClient(app).post("/ask/rag", json={"question": question, "use_error_hints": True})
    assert response.json()["sources"][0]["source_url"].endswith("#string_type")
    assert response.json()["finish_reason"] == "stop"


def test_raw_mode_and_plain_question_are_unchanged():
    for question, enabled in [(raw(PATH, BODY), False), ("FastAPI 如何定义路由？", True)]:
        with patch("search_docs.search_docs", return_value=[MODEL]) as lookup:
            assert search_docs.retrieve(question, use_error_hints=enabled) == [MODEL]
        lookup.assert_called_once_with(question)


def test_unknown_error_falls_back_and_retains_its_location():
    error = {"type": "unknown_code", "loc": ["body", "items", 0, "name"]}
    plans = error_hints.build_search_queries(raw(error, PATH))
    assert len(plans) == 2
    assert "body.items[0].name" in error_hints.describe_errors(raw(error, PATH))[0]["summary"]


def test_many_errors_bound_work_and_keep_diagnostics():
    question = raw(*[{"type": f"unknown_{i}", "loc": ["query", str(i)]} for i in range(50)])
    with patch("search_docs.search_docs", return_value=[MODEL]) as lookup:
        docs = search_docs.retrieve(question, use_error_hints=True)
    assert 1 <= lookup.call_count <= 3
    assert docs == [MODEL]
    assert len(error_hints.describe_errors(question)) == 50


@pytest.mark.parametrize("content,reason,status", [("部分回答", "length", 200), (" ", "stop", 502)])
def test_incomplete_generation_is_visible(content, reason, status):
    with patch("main.OpenAI") as api:
        choice = api.return_value.__enter__.return_value.chat.completions.create.return_value.choices[0]
        choice.message.content = content
        choice.finish_reason = reason
        response = TestClient(app).post("/ask", json={"question": "test"})
    assert response.status_code == status
    if status == 200:
        assert response.json()["finish_reason"] == reason
        assert "截断" in response.json()["answer"]


def test_multiple_errors_prompt_requires_joint_retest():
    with patch("search_docs.search_docs", return_value=[MODEL]), patch("main.OpenAI") as api:
        create = api.return_value.__enter__.return_value.chat.completions.create
        create.return_value.choices[0].message.content = "ok"
        TestClient(app).post("/ask/rag", json={"question": raw(PATH, BODY), "use_error_hints": True})
    messages = create.call_args.kwargs["messages"]
    assert "同一次请求" in messages[0]["content"]
    assert all(path in messages[-1]["content"] for path in ("path.item_id", "body.error"))
