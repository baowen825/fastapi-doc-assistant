"""2.1 回归测试。所有检索数据来自内存，模型调用被替换。"""
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from evidence import Evidence
from main import app
from ranking import bm25, document, reciprocal_rank_fusion
from retrieval import route_query, retrieve_evidence


def doc(anchor, body):
    return document({"title": "FastAPI", "source_url": "https://example.org/body/",
                     "text": f"## Topic {{ #{anchor} }}\n{body}"})


BODY = doc("create-your-data-model", "Fields without default values are required.")
EDITOR = doc("editor-support", "Editor support for type hints and completion.")
HTTP = doc("errors", "Raise HTTPException with detail, headers or status_code.")


def error(where, field, kind):
    return {"loc": [where, field], "type": kind}


def raw(*errors):
    return json.dumps({"detail": errors})


def test_document_identity_and_section():
    assert BODY.source_url == "https://example.org/body/#create-your-data-model"
    assert BODY.metadata["section"] == "Topic"
    assert BODY.id == doc("create-your-data-model", "New wording").id
    assert BODY.id != EDITOR.id
    assert BODY.content.startswith("Fields")


def test_keyword_matching_and_no_empty_votes():
    docs = [BODY, EDITOR, HTTP]
    assert bm25("HTTPException status_code", docs)[0].id == HTTP.id
    assert bm25("编辑器自动补全", docs)[0].id == EDITOR.id
    assert bm25("notInThisCorpus", docs) == []
    assert bm25("!!!", []) == []
    assert EDITOR.score is None


def test_rrf_combines_ranks_not_raw_scores_or_duplicates():
    huge = HTTP.model_copy(update={"score": 999})
    results = reciprocal_rank_fusion([huge, huge, BODY], [EDITOR, BODY])
    assert results[0].id == BODY.id
    assert results[0].score == pytest.approx(2 / 62)
    assert len(results) == 3
    assert next(d for d in results if d.id == HTTP.id).score == pytest.approx(1 / 61)
    assert HTTP.score is None


@pytest.mark.parametrize("text", [
    "422", "我的 FastAPI 接口返回了 422。", "422 Unprocessable Content",
    "FastAPI 返回 Field required，具体哪里错了？", "Input should be a valid integer",
    '{"detail":[]}', '{"detail":[{"type":"missing"}]}',
])
def test_clarification_does_not_query_or_charge(text):
    assert route_query(text).name == "clarify"
    with patch("search_docs.search_docs") as vector, patch("main.OpenAI") as api:
        response = TestClient(app).post("/ask/rag", json={"question": text, "use_error_hints": True})
    assert response.status_code == 200
    assert response.json()["sources"] == []
    assert "detail" in response.json()["answer"]
    vector.assert_not_called()
    api.assert_not_called()


def test_language_route_fuses_and_marks_channels():
    question = "FastAPI 请求体缺少必填字段为什么返回 422？"
    with patch("retrieval.read_documents", return_value=[BODY, EDITOR]), \
         patch("search_docs.search_docs", return_value=[
             {"title": BODY.title, "source_url": "https://example.org/body/",
              "text": "## Topic { #create-your-data-model }\nFields without default values are required."}
         ]):
        result = retrieve_evidence(question)
    assert result.route == "hybrid"
    assert result.items[0].id == BODY.id
    assert set(result.items[0].metadata["ranks"]) == {"bm25", "vector"}
    assert len({item.id for item in result.items}) == len(result.items)


def test_exact_rules_do_not_load_an_index_or_duplicate_fields():
    data = raw(error("body", "category", "literal_error"),
               error("body", "x", "int_parsing"), error("query", "y", "int_parsing"))
    with patch("search_docs.search_docs") as vector, patch("retrieval.read_documents") as read:
        result = retrieve_evidence(data)
    assert result.route == "rules"
    assert {item.id for item in result.items} == {"rule:int_parsing", "rule:literal_error"}
    assert all(isinstance(item, Evidence) for item in result.items)
    assert result.items == retrieve_evidence(raw(*reversed(json.loads(data)["detail"]))).items
    read.assert_not_called()
    vector.assert_not_called()


def test_all_four_rules_survive_in_api_and_prompt():
    data = raw(error("path", "id", "int_parsing"), error("query", "price", "float_parsing"),
               error("query", "size", "greater_than_equal"), error("body", "code", "string_too_short"))
    with patch("main.complete_answer", return_value={"answer": "ok"}) as model:
        response = TestClient(app).post("/ask/rag", json={"question": data, "use_error_hints": True})
    payload = response.json()
    assert [s["number"] for s in payload["sources"]] == [1, 2, 3, 4]
    assert len(payload["diagnostics"]) == 4
    prompt = model.call_args.args[0][-1]["content"]
    for src in payload["sources"]:
        assert f"[{src['number']}]" in prompt
        assert src["source_url"].endswith("#" + src["section"])


def test_mixed_unknown_keeps_known_rule_and_bounds_queries():
    data = raw(error("body", "n", "string_type"),
               *(error("query", str(i), f"other_{i}") for i in range(50)))
    with patch("search_docs.search_docs", return_value=[]) as vector, \
         patch("retrieval.read_documents", return_value=[]):
        result = retrieve_evidence(data)
    assert result.route == "mixed"
    assert result.items[0].id == "rule:string_type"
    assert 1 <= vector.call_count <= 3


def test_keyword_fallback_when_vector_index_missing():
    with patch("search_docs.search_docs", side_effect=FileNotFoundError("index missing")), \
         patch("retrieval.read_documents", return_value=[HTTP]):
        result = retrieve_evidence("HTTPException")
        assert result.items[0].id == HTTP.id
        assert result.items[0].metadata["ranks"] == {"bm25": 1}
        with pytest.raises(FileNotFoundError):
            retrieve_evidence("unsupportedTerm")
        missing = retrieve_evidence(raw(error("body", "field", "missing")))
        assert "rule:missing" in {d.id for d in missing.items}


def test_legacy_switch_preserves_vector_only():
    with patch("search_docs.search_docs", return_value=[]) as vector, patch("retrieval.read_documents") as read:
        result = retrieve_evidence("422", use_error_hints=False)
    assert result.route == "vector"
    vector.assert_called_once_with("422")
    read.assert_not_called()


def test_evaluation_distinguishes_top_three_from_complete_rule_coverage():
    from eval_retrieval import score

    targets = [["missing", "create-your-data-model"], ["int_type"]]
    anchors = ["missing", "other", "third", "int_type"]
    assert not score(anchors[:3], targets)["covered"]
    assert score(anchors, targets) == {"anchors": anchors, "ranks": [1, 4], "covered": True}
    assert score([], [])["covered"] is None


def test_standalone_rule_codes_and_incomplete_payloads():
    assert route_query("int_parsing").name == "rules"
    assert route_query("literal_error 怎么修改？").name == "mixed"
    assert route_query('{"detail":"Not Found"}').name == "hybrid"
    assert route_query('{"detail":[{"loc":["body","x"],"type":"missing"}]}').name == "mixed"
    assert route_query('{"detail":[{"type":"missing","loc":[] }]}').name == "clarify"
    assert route_query("为什么我的 FastAPI 返回了 422？").name == "clarify"
    assert route_query("422 请求体缺少字段怎么办？").name == "hybrid"


def test_same_rule_in_different_locations_has_a_single_id():
    question = raw(error("body", "title", "missing"), error("query", "q", "missing"))
    with patch("retrieval.read_documents", return_value=[]), patch("search_docs.search_docs", return_value=[]):
        result = retrieve_evidence(question)
    assert [r.id for r in result.items] == ["rule:missing"]


def test_unrelated_document_cannot_replace_a_direct_rule():
    question = raw(error("body", "name", "missing"))
    with patch("retrieval.read_documents", return_value=[EDITOR]), patch("search_docs.search_docs", return_value=[]):
        result = retrieve_evidence(question)
    assert [r.id for r in result.items] == ["rule:missing"]


def test_default_fusion_uses_plain_rrf_and_guard_is_opt_in():
    extra = doc("extra", "Extra text")
    keyword = [HTTP, EDITOR, BODY, extra]
    vector = [EDITOR, BODY, extra]
    default = reciprocal_rank_fusion(keyword, vector)
    assert [item.id for item in default] == [EDITOR.id, BODY.id, extra.id]
    results = reciprocal_rank_fusion(keyword, vector, keep_leaders=True)
    assert len(results) == 3
    assert {HTTP.id, EDITOR.id} <= {item.id for item in results}
    assert results[0].id == EDITOR.id


def test_fusion_does_not_duplicate_leaders_and_respects_limit():
    results = reciprocal_rank_fusion([BODY, EDITOR], [BODY, HTTP], limit=1)
    assert [item.id for item in results] == [BODY.id]
    assert reciprocal_rank_fusion([], []) == []


def test_exact_code_without_underscore_and_plain_language_missing():
    assert route_query("missing").rules == ("missing",)
    assert route_query("my field is missing").name == "hybrid"


def test_incomplete_422_with_error_and_followup_routes_to_clarify():
    assert route_query("我的接口返回了 422 报错，怎么办？").name == "clarify"
    assert route_query("422 错误怎么解决").name == "clarify"
    assert route_query("FastAPI 422 报错里 loc 是什么意思？").name == "hybrid"


def test_same_title_has_separate_anchors_and_no_cross_channel_duplicates():
    first = doc("first", "The first rule")
    second = doc("second", "Another rule")
    docs = reciprocal_rank_fusion([first, second], [second, first])
    assert len(docs) == 2
    assert [item.id for item in docs] == [second.id, first.id]
    assert docs[0].metadata["ranks"] == {"bm25": 2, "vector": 1}


def test_api_checker_validates_real_responses_without_generation():
    from eval_retrieval import verify_api

    rows = [("422", "clarify", []), ("int_parsing", "rules", ["int_parsing"])]
    with patch("main.OpenAI") as sdk:
        counts = verify_api(rows)
        sdk.assert_not_called()
        assert counts == {"requests": 2, "mock_answers": 1, "clarifications": 1}
        with pytest.raises(AssertionError, match="sources"):
            verify_api([("int_parsing", "rules", ["wrong-section"])])
