"""Apply explicit scalar edits to a fresh, host-free request. Replay only the toy app."""
from copy import deepcopy
import re
from typing import Literal
from urllib.parse import quote

from fastapi.testclient import TestClient
from pydantic import Field

from contracts import ContractInput, RequestSample, validate_sample
from order_example import api as order_api
from repair import RepairInput, StrictModel, lookup, suggest_repairs


class Change(StrictModel):
    target: list[str | int] = Field(min_length=2, max_length=32)
    state: Literal["absent", "found"]
    old: str | int | float | bool | None
    value: str | int | float | bool
    confirmed: bool


class CopyInput(StrictModel):
    original: RepairInput
    changes: list[Change] = Field(min_length=1, max_length=20)
    demo: bool = False


def set_value(sample, change, endpoint):
    source, *keys = change.target
    value = change.value
    if isinstance(value, str) and (not value.strip() or value == "[已隐藏]" or len(value) > 4000):
        raise ValueError("请提供有效的新值，勿使用脱敏占位符。")
    if source == "path":
        if not endpoint or len(keys) != 1 or not isinstance(value, str) or not re.fullmatch(
            r"[A-Za-z0-9_+-]{1,128}", value
        ):
            raise ValueError("路径改动仅接受单个简单路径段，需要接口定义。")
        template = endpoint.split(" ", 1)[1].split("/")
        marker = "{" + str(keys[0]) + "}"
        if template.count(marker) != 1:
            raise ValueError("无法唯一定位路径参数。")
        parts = sample["path"].split("/")
        parts[template.index(marker)] = quote(value, safe="+")
        sample["path"] = "/".join(parts)
        return
    if source == "query" and (len(keys) != 1 or not isinstance(value, str)):
        raise ValueError("查询参数请逐项填写文本。")
    parent = lookup(sample.get(source), keys[:-1])
    key = keys[-1]
    if isinstance(parent, dict) and isinstance(key, str):
        parent[key] = value
    elif isinstance(parent, list) and isinstance(key, int) and 0 <= key < len(parent):
        parent[key] = value
    else:
        raise ValueError("无法安全定位父字段，请先检查请求结构。")


def static_check(sample, document):
    contract = ContractInput(document=document, method=sample["method"], path=sample["path"])
    fields = {key: sample[key] for key in ("query", "body") if key in sample}
    return validate_sample(contract, RequestSample(**fields), skip_headers=True)


def replay_order(sample):
    # There is no URL, hostname or transport supplied by the caller.
    if sample["method"] != "POST" or not re.fullmatch(r"/orders/[a-zA-Z0-9_+-]{1,128}", sample["path"]):
        raise ValueError("内置复测仅支持示例订单。")
    with TestClient(order_api) as sandbox:
        response = sandbox.post(sample["path"], params=sample["query"], json=sample.get("body"))
    errors = [{"loc": e["loc"], "type": e["type"]} for e in response.json().get("detail", [])]
    return {"status": response.status_code, "errors": errors}


def build_copy(data: CopyInput):
    src = data.original
    if src.use_model or not src.method or not src.path or src.path.startswith("//"):
        raise ValueError("生成副本需要明确的相对路径和请求方法，不接受模型调用。")
    if data.demo and src.document != order_api.openapi():
        raise ValueError("演示复测需要内置订单接口定义。")
    plan = suggest_repairs(src, None)
    original = {"method": src.method, "path": src.path, "query": src.query}
    if "body" in src.model_fields_set:
        original["body"] = src.body
    sample = deepcopy(original)
    seen = set()
    for change in data.changes:
        target = tuple(change.target)
        matching = [s for s in plan["suggestions"] if s["target"] == change.target]
        if not change.confirmed or len(matching) != 1 or target in seen:
            raise ValueError("请逐项确认，且每个报错字段只能修改一次。")
        seen.add(target)
        item = matching[0]
        old = item.get("old")
        if (item["action"] == "check_request" or item["state"] != change.state or
                type(old) is not type(change.old) or old != change.old):
            raise ValueError("字段位置或原值不一致，请重新分析。")
        if type(old) is type(change.value) and old == change.value:
            raise ValueError("新值与原值相同，请重新填写。")
        if item["type"] == "int_parsing" and not re.fullmatch(r"[+-]?[0-9]+", str(change.value)):
            raise ValueError("该字段需要整数，请检查新值。")
        if item["type"] == "string_type" and not isinstance(change.value, str):
            raise ValueError("该字段需要字符串。")
        set_value(sample, change, plan["endpoint"])

    result = {"copy": sample, "changes": [c.model_dump(exclude={"confirmed"}) for c in data.changes],
              "static": None, "replay": None}
    pair = {"before":original, "after":sample}
    if src.document is not None:
        reports = {name:static_check(item, src.document) for name, item in pair.items()}
        if reports["after"]["endpoint"] != plan["endpoint"]:
            raise ValueError("改动后匹配到了其他接口，已取消。")
        result["static"] = reports
    if data.demo:
        result["replay"] = {name:replay_order(item) for name, item in pair.items()}
    return result
