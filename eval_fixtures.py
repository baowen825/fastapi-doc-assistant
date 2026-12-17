"""Extra FastAPI fixtures. These 20 cases never go to a paid model."""
import json
from typing import Literal

from fastapi import FastAPI, Query
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field


class Buyer(BaseModel):
    email: str


class Order(BaseModel):
    model_config = ConfigDict(extra="forbid")
    buyer: Buyer
    tags: list[str]
    units: int
    code: str = Field(min_length=3)
    category: Literal["book", "toy"] = "book"


api = FastAPI()


@api.post("/orders/{order_id}")
def order(order_id: int, payload: Order, page: int, active: bool = True,
          price: float = 0, size: int = Query(10, ge=1, le=100)):
    return {"ok": True}


GOOD = {"buyer": {"email": "sample@example.org"}, "tags": ["book"], "units": 1, "code": "ABC"}
# Name, relative URL, body, expected error types. Any omission is deliberate.
CASES = [
    ("index-string", "1?page=1", {**GOOD, "tags": ["ok", 2]}, ["string_type"]),
    ("object-in-int", "1?page=1", {**GOOD, "units": {}}, ["int_type"]),
    ("invalid-units", "1?page=1", {**GOOD, "units": "abc"}, ["int_parsing"]),
    ("bad-bool", "1?page=1&active=maybe", GOOD, ["bool_parsing"]),
    ("bad-float", "1?page=1&price=no", GOOD, ["float_parsing"]),
    ("not-list", "1?page=1", {**GOOD, "tags": "book"}, ["list_type"]),
    ("size-under", "1?page=1&size=0", GOOD, ["greater_than_equal"]),
    ("size-over", "1?page=1&size=101", GOOD, ["less_than_equal"]),
    ("short-code", "1?page=1", {**GOOD, "code": "X"}, ["string_too_short"]),
    ("extra-key", "1?page=1", {**GOOD, "coupon": 1}, ["extra_forbidden"]),
    ("nested-and-type", "1?page=1", {**GOOD, "buyer": {}, "units": None}, ["missing", "int_type"]),
    ("two-missing", "1", {**GOOD, "buyer": {}}, ["missing", "missing"]),
    ("two-indices", "1?page=1", {**GOOD, "tags": [1, 2]}, ["string_type", "string_type"]),
    ("three-places", "abc?page=1&active=maybe", {**GOOD, "tags": 1}, ["int_parsing", "bool_parsing", "list_type"]),
    ("status-only-2", None, "422 Unprocessable Content", []),
    # Five final checks. Keep unsupported and over-budget cases visible.
    ("literal", "1?page=1", {**GOOD, "category": "pen"}, ["literal_error"]),
    ("four-types", "abc?page=1&price=no&size=0", {**GOOD, "code": "x"},
     ["int_parsing", "float_parsing", "greater_than_equal", "string_too_short"]),
    ("same-code-mixed", "a?page=b", {**GOOD, "units": "bad"}, ["int_parsing"] * 3),
    ("mixed-limits", "1?page=1&size=980", {**GOOD, "tags": [None]}, ["less_than_equal", "string_type"]),
    ("phrase-only", None, "Input should be a valid integer", []),
]


def extra_cases():
    rows = []
    client = TestClient(api)
    good = client.post("/orders/1?page=1", json=GOOD)
    if good.status_code != 200:
        raise ValueError("Valid fixture failed")
    for name, path, body, expected in CASES:
        if path is None:
            rows.append((name, body))
            continue
        response = client.post("/orders/" + path, json=body)
        if response.status_code != 422 or sorted(e["type"] for e in response.json()["detail"]) != sorted(expected):
            raise ValueError(f"Unexpected fixture: {name}")
        rows.append((name, json.dumps(response.json(), ensure_ascii=False, separators=(",", ":"))))
    return rows


# Reference labels are separate from the ranking logic. Each inner list is
# one rule: any listed anchor supports it. Repeated fields may share a rule.
BODY = ["create-your-data-model", "missing"]
QUERY = ["required-query-parameters", "missing"]
PATH = ["override-the-default-exception-handlers", "int_parsing"]
QUERY_INT = ["query-parameters", "int_parsing"]
ORIGINAL = {
    "body-missing-error": [BODY], "query-integer": [QUERY_INT],
    "body-string-type": [["string_type"]], "body-missing-question": [BODY],
    "query-missing-page": [QUERY], "path-integer": [PATH],
    "nested-body-missing": [BODY], "path-and-body": [PATH, BODY],
    "only-status": [], "only-message": [],
}


def required_sections(name):
    if name in ORIGINAL:
        return ORIGINAL[name]
    if name == "two-missing":
        return [QUERY, BODY]
    if name == "nested-and-type":
        return [BODY, ["int_type"]]
    if name == "three-places":
        return [PATH, ["bool_parsing"], ["list_type"]]
    if name == "four-types":
        return [PATH, ["float_parsing"], ["greater_than_equal"], ["string_too_short"]]
    expected = next(row[3] for row in CASES if row[0] == name)
    return [[code] for code in dict.fromkeys(expected)]
