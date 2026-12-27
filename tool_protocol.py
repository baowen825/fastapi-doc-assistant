"""V2.5.3 data boundary. Only allowlisted codes and scalar constraints reach the model."""
import json
import math
import re
from time import monotonic
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import Field

from repair import StrictModel, ask_for
from retrieval import RULE_TEXT, retrieve_for_error
from tool_calling import (LookupArgs, LookupConsent, RepairLookup, read_field_constraints,
                          safe_limits, unique_object)

FIELD = "read_field_constraints"
SEARCH = "search_validation_evidence"
ANCHORS = {
    ("body", "missing"): {
        "https://fastapi.tiangolo.com/tutorial/body/#create-your-data-model": "body_required",
    },
    ("query", "missing"): {
        "https://fastapi.tiangolo.com/tutorial/query-params/#required-query-parameters": "query_required",
    },
}
FACTS = {**RULE_TEXT, "body_required": "请求体中没有默认值的必填字段需要提供。",
         "query_required": "请在查询参数中提供声明为必填的值。"}
LOCATIONS = {"path": "路径参数", "body": "请求体", "query": "查询参数"}


class ProtocolError(ValueError):
    """Only these fixed codes may cross the response boundary."""

    def __init__(self, code):
        self.code = code if code in (
            "protocol_finish", "protocol_batch", "protocol_id", "protocol_args",
            "protocol_scope", "protocol_terminal", "protocol_need", "protocol_ref", "protocol_shape",
        ) else "protocol_shape"
        super().__init__(self.code)


def _invalid_number(_):
    raise ValueError("invalid number")


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("invalid number")
    return value


def strict_json_loads(raw):
    value = json.loads(raw, object_pairs_hook=unique_object,
                       parse_constant=_invalid_number, parse_float=_finite)
    # Reject unpaired UTF-16 escapes before they reach a response or transport.
    encode(value).encode("utf-8")
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


async def _body(request, schema, *, max_bytes, label="只读工具", started_attr="tools_started"):
    # Validate raw bytes first. FastAPI's default JSON handling collapses duplicate keys.
    setattr(request.state, started_attr, monotonic())
    try:
        if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
            raise ValueError("expected JSON")
        if int(request.headers.get("content-length", "0")) > max_bytes:
            raise HTTPException(413, f"{label}请求体过大。")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > max_bytes:
                raise HTTPException(413, f"{label}请求体过大。")
            raw.extend(chunk)
        data = strict_json_loads(raw.decode("utf-8"))
        return schema.model_validate(data)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise HTTPException(422, f"请求格式不符合{label}协议，请检查字段与 JSON。") from None


async def repair_body(request: Request):
    return await _body(request, RepairLookup, max_bytes=2 * 1024 * 1024)


async def plugin_body(request: Request):
    return await _body(request, LookupConsent, max_bytes=1024)


def search_validation_evidence(items, error_index):
    item = items[error_index - 1]
    location, kind = item["target"][0], item["type"]
    retrieved = retrieve_for_error(location, kind)
    anchors = ANCHORS.get((location, kind), {})
    facts = []
    seen = set()
    for row in retrieved.items:
        if row.source_type == "error_rule" and kind in RULE_TEXT and row.id == "rule:" + kind:
            fact = kind
        elif row.source_type == "official_doc" and row.source_url in anchors:
            fact = anchors[row.source_url]
        else:
            continue
        if fact in seen:
            continue
        seen.add(fact)
        facts.append({"ref": len(facts) + 1, "kind": row.source_type, "fact": fact})
        if len(facts) == 3:
            break
    return {"error_index": error_index, "status": retrieved.status if facts else "empty",
            "items": facts}


def permissions(items):
    """Preserve source indices. Unknown input is not evidence of a missing value."""
    errors, available, allowed_needs = [], set(), {}
    local_question = None
    for i, item in enumerate(items, 1):
        if item["state"] == "hidden" or item["action"] == "check_request":
            continue
        kind = item["type"]
        loc = item["target"][0]
        if kind == "json_invalid":
            continue
        if item["state"] == "absent":
            local_question = local_question or ask_for(item["target"])
            continue
        limits = safe_limits(item)
        known = kind in RULE_TEXT
        if known and not limits and item["state"] == "found" and len(items) == 1:
            # The local explanation already includes the complete applicable rule.
            continue
        if not known and not limits:
            local_question = local_question or "请核对脱敏后的报错详情与接口定义。"
            continue
        if limits:
            available.add((FIELD, i))
        if known:
            available.add((SEARCH, i))
        needs = []
        if not limits:
            needs.append("contract")
        if not known or item["state"] == "unknown":
            needs.append("detail")
        if item["state"] == "found" and item["action"] == "ask_user":
            needs.append("business_value")
        allowed_needs[i] = needs
        errors.append({"error_index": i, "location": loc, "error_type": kind if known else "unknown"})
    return errors, available, allowed_needs, local_question


def definitions(available):
    result = []
    for name, desc in [(FIELD, "核对字段约束和候选来源"), (SEARCH, "查错误规则与官方文档事实码")]:
        indices = sorted(i for key, i in available if key == name)
        if indices:
            params = LookupArgs.model_json_schema()
            params["properties"]["error_index"]["enum"] = indices
            result.append({"type": "function", "function": {
                "name": name, "description": desc, "parameters": params}})
    return result


def parse_call(choice, available, seen_ids):
    if choice.finish_reason != "tool_calls":
        raise ProtocolError("protocol_finish")
    calls = choice.message.tool_calls
    if not calls or len(calls) != 1:
        raise ProtocolError("protocol_batch")
    call = calls[0]
    if (getattr(call, "type", None) != "function" or not isinstance(getattr(call, "id", None), str)
            or not re.fullmatch(r"[\x21-\x7e]{1,256}", call.id) or call.id in seen_ids):
        raise ProtocolError("protocol_id")
    raw = getattr(call.function, "arguments", None)
    if not isinstance(raw, str) or len(raw) > 256:
        raise ProtocolError("protocol_args")
    try:
        args = LookupArgs.model_validate(strict_json_loads(raw))
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ProtocolError("protocol_args") from None
    key = (call.function.name, args.error_index)  # sole argument, canonical integer
    if key not in available:
        raise ProtocolError("protocol_scope")
    canonical = {"id": call.id, "type": "function",
                 "function": {"name": key[0], "arguments": encode(args.model_dump())}}
    return key, canonical


def execute(items, key):
    name, index = key
    action = {FIELD: read_field_constraints, SEARCH: search_validation_evidence}[name]
    return action(items, index)


class Explain(StrictModel):
    route: Literal["explain"]
    steps: list[int] = Field(min_length=1, max_length=2)


class Clarify(LookupArgs):
    route: Literal["clarify"]
    need: Literal["business_value", "contract", "detail"]


def _render_step(number, result):
    prefix = f"第 {result['error_index']} 项"
    if "constraints" in result:
        source = {"same_name_query": "同名查询参数不能代替路径值，请确认候选。",
                  "converted": "请确认格式转换候选。", "none": "请自行核对实际值。"}
        return (prefix + LOCATIONS[result["location"]] + "的约束为 " + encode(result["constraints"])
                + "。" + source[result["candidate_source"]])
    suffix = "（已降级到本机可用资料）" if result["status"] == "degraded" else ""
    return prefix + suffix + " " + " ".join(
        f"[{number}.{row['ref']}] {FACTS[row['fact']]}" for row in result["items"])


def render_terminal(choice, items, results, allowed_needs):
    raw = choice.message.content
    if (choice.finish_reason != "stop" or choice.message.tool_calls
            or not isinstance(raw, str) or len(raw) > 512):
        raise ProtocolError("protocol_terminal")
    try:
        data = strict_json_loads(raw)
        if not isinstance(data, dict):
            raise ValueError
        schema = Clarify if data.get("route") == "clarify" else Explain
        decision = schema.model_validate(data)
    except (ValueError, TypeError, RecursionError, OverflowError):
        raise ProtocolError("protocol_terminal") from None
    if isinstance(decision, Clarify):
        i = decision.error_index
        if decision.need not in allowed_needs.get(i, ()):
            raise ProtocolError("protocol_need")
        prompt = {"business_value": ask_for(items[i-1]["target"]),
                  "contract": "请补充匹配的脱敏 OpenAPI 接口定义。",
                  "detail": "请核对同一次请求的脱敏 detail、位置和错误类型。"}
        return "clarify", f"第 {i} 项，" + prompt[decision.need]
    steps = decision.steps
    if len(set(steps)) != len(steps) or any(
        not 1 <= n <= len(results) or results[n-1].get("status") == "empty" for n in steps
    ):
        raise ProtocolError("protocol_ref")
    return "explain", "\n".join(_render_step(n, results[n-1]) for n in steps)
