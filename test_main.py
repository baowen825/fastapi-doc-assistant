from unittest.mock import patch
from openai import APITimeoutError, APIConnectionError
import httpx2

from fastapi.testclient import TestClient
from main import app


def test_health():
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

def test_case_requires_error():
    client = TestClient(app)
    response = client.post("/cases", json={"title": "接口连不上"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "error"]

def test_ask_timeout():
    with patch("main.OpenAI") as mock_openai:
        fake_client = mock_openai.return_value.__enter__.return_value
        fake_client.chat.completions.create.side_effect = APITimeoutError(
            request=httpx2.Request(
                "POST",
                "https://api.deepseek.com/chat/completions",
            )
        )

        client = TestClient(app)
        response = client.post("/ask", json={"question": "HTTP 是什么？"})

    assert response.status_code == 504
    assert response.json() == {"detail": "模型响应超时，请稍后重试"}

def test_ask_connection_error():
    with patch("main.OpenAI") as mock_openai:
        fake_client = mock_openai.return_value.__enter__.return_value
        fake_client.chat.completions.create.side_effect = APIConnectionError(
            request=httpx2.Request(
                "POST",
                "https://api.deepseek.com/chat/completions",
            )
        )

        client = TestClient(app)
        response = client.post("/ask", json={"question": "HTTP 是什么？"})

    assert response.status_code == 502
    assert response.json() == {
        "detail": "暂时无法连接模型服务，请稍后重试"
    }


def test_rag_returns_retrieved_sources():
    question = "请求体缺少字段为什么会返回 422？"
    document = {
        "title": "FastAPI Request Body",
        "source_url": "https://fastapi.tiangolo.com/tutorial/body/",
        "text": "Fields without a default value are required.",
    }
    with patch("search_docs.search_docs", return_value=[document]) as lookup:
        with patch("main.OpenAI") as mock_openai:
            create = mock_openai.return_value.__enter__.return_value.chat.completions.create
            create.return_value.choices[0].message.content = "补上缺失的必填字段。[1]"

            response = TestClient(app).post("/ask/rag", json={"question": question})

    assert response.status_code == 200
    assert response.json() == {
        "answer": "补上缺失的必填字段。[1]",
        "sources": [{
            "number": 1,
            "title": document["title"],
            "source_url": document["source_url"],
        }],
    }
    lookup.assert_called_once_with(question)
    messages = create.call_args.kwargs["messages"]
    assert any(document["text"] in message["content"] for message in messages)
    assert any(question in message["content"] for message in messages)



def test_rag_uses_error_hints_for_search_only():
    question = '{"detail":[{"loc":["body","error"],"type":"missing"}]}'
    passage = {
        "title": "FastAPI Request Body",
        "source_url": "https://fastapi.tiangolo.com/tutorial/body/",
        "text": "## Create your data model { #create-your-data-model }\nRequired fields have no default.",
    }

    with patch("search_docs.search_docs", return_value=[passage]) as lookup:
        with patch("main.complete_answer", return_value={"answer": "补上缺失的 error 字段。[1]"}) as model:
            response = TestClient(app).post(
                "/ask/rag", json={"question": question, "use_error_hints": True}
            )

    assert response.status_code == 200
    retrieval_query = lookup.call_args.args[0]
    assert "request body" in retrieval_query and "required fields" in retrieval_query
    assert question in model.call_args.args[0][-1]["content"]
    assert response.json()["sources"][0]["section"] == "Create your data model"
    assert response.json()["sources"][0]["source_url"].endswith("#create-your-data-model")



def test_rag_keeps_full_nested_error_location():
    question = '{"detail":[{"loc":["body","customer","email"],"type":"missing","input":{}}]}'
    passage = {"title": "FastAPI Request Body", "source_url": "https://fastapi.tiangolo.com/tutorial/body/", "text": "Model fields without a default are required."}
    with patch("search_docs.search_docs", return_value=[passage]):
        with patch("main.complete_answer", return_value={"answer": "补上 email。"}) as model:
            response = TestClient(app).post("/ask/rag", json={"question": question})

    assert response.status_code == 200
    diagnostics = response.json()["diagnostics"]
    assert diagnostics[0]["loc"] == ["body", "customer", "email"]
    assert diagnostics[0]["type"] == "missing"
    assert "缺少必填字段 body.customer.email" in diagnostics[0]["summary"]
    assert "局部对象" in diagnostics[0]["summary"]
    message = model.call_args.args[0][-1]["content"]
    assert question in message
    assert diagnostics[0]["summary"] in message
