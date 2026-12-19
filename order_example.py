"""Isolated example application shared by the evaluation and the web demo."""
from typing import Literal
from fastapi import FastAPI, Query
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
