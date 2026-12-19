"""Real validation against one in-process, side-effect-free FastAPI example."""
import json
from urllib.parse import urlencode

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from contracts import ContractInput, RequestSample, validate_sample
from error_hints import describe_errors
from order_example import api, GOOD
from retrieval import retrieve_evidence

router = APIRouter()


class OrderAttempt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str = Field(min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9_+-]+$")
    price: str = Field(max_length=64)
    size: str = Field(max_length=64)
    code: str = Field(max_length=80)
    query_id: str = Field(default="", max_length=40)


@router.post("/ask/demo")
def replay(data: OrderAttempt):
    path = "/orders/" + data.order_id
    query = {"page":"1", "price":data.price, "size":data.size}
    if data.query_id:
        query["order_id"] = data.query_id
    body = {**GOOD, "code":data.code}
    spec = ContractInput(document=api.openapi(), path=path, method="POST")
    checked = validate_sample(spec, RequestSample(query=query, body=body))
    # The target app and HTTP method are fixed here. No user-supplied URLs.
    with TestClient(api) as sandbox:
        response = sandbox.post(path, params=query, json=body)
    errors = []
    if response.status_code == 422:
        raw = json.dumps(response.json(), ensure_ascii=False)
        evidence = {e.metadata["section"]:e for e in retrieve_evidence(raw).items}
        for item in describe_errors(raw):
            rule = evidence.get(item["type"])
            errors.append({"field":".".join(map(str,item["loc"])), "type":item["type"],
                           "text":rule.content if rule else item["summary"],
                           "source":rule.source_url if rule else None})
    return {"fields":data.model_dump(), "url":path+"?"+urlencode(query), "body":body,
            "query":query, "status":response.status_code, "response":response.json(),
            "static":checked, "errors":errors}


@router.get("/ask/demo")
def order_demo():
    original = OrderAttempt(order_id="abc", price="no", size="0", code="x")
    misplaced = OrderAttempt(order_id="abc", query_id="123", price="12.5", size="1", code="ABC")
    fixed = OrderAttempt(order_id="123", price="12.5", size="1", code="ABC")
    return {"stages":[replay(s) for s in (original, misplaced, fixed)], "document":api.openapi()}
