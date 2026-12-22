"""Field-level suggestions only. No mutation, business request or record write."""
import json
import re
from typing import Literal

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, field_validator

from contracts import ContractInput, parameter_value, read_operation
from retrieval import RULE_TEXT, rule_evidence

Action = Literal["ask_user", "confirm_candidate", "check_request"]
UNKNOWN = object()
ABSENT = object()
PRIVATE = re.compile(r"password|passwd|secret|token|cookie|authorization|apikey|session|"
                     r"authcode|authkey|accesskey|signature|fullname|email|phone|mobile|idcard|"
                     r"^(auth|xauth|key|pwd|pass|jwt|tel|sid|csrf|xsrf)$|密码|邮箱|手机|身份证|姓名", re.I)
LIMITS = ("type", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
          "minLength", "maxLength", "minItems", "maxItems")


class StrictModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class ReportedError(StrictModel):
    loc: list[str | int] = Field(min_length=1, max_length=32)
    type: str = Field(min_length=1, max_length=100)

    @field_validator("loc")
    @classmethod
    def check_location(cls, loc):
        if loc[0] not in ("path", "query", "body"):
            raise ValueError("仅支持 path、query 和 body。")
        if any(isinstance(x, int) and x < 0 for x in loc):
            raise ValueError("数组下标不能为负数。")
        return loc


class RepairInput(StrictModel):
    detail: list[ReportedError] = Field(min_length=1, max_length=20)
    method: Literal["POST","GET","PUT","PATCH","DELETE","HEAD","OPTIONS"] | None = None
    path: str | None = Field(default=None, max_length=1024, pattern=r"^/[^?#]*$")
    query: dict = Field(default_factory=dict)
    body: object = None
    document: dict | None = None
    use_model: bool = False


class Decision(StrictModel):
    index: int
    action: Action


class Decisions(StrictModel):
    suggestions: list[Decision]


def lookup(root, keys):
    for key in keys:
        if root is UNKNOWN:
            return UNKNOWN
        if isinstance(root, dict) and isinstance(key, str):
            root = root.get(key, ABSENT)
        elif isinstance(root, list) and isinstance(key, int) and 0 <= key < len(root):
            root = root[key]
        else:
            return ABSENT
    return root


def field_schema(operation, location):
    source, *keys = location
    if source == "body":
        schema = operation.get("body", {}).get("schema", {})
        for key in keys:
            schema = (schema.get("items", {}) if isinstance(key, int)
                      else schema.get("properties", {}).get(key, {}))
        return schema
    for param in operation.get("parameters", []):
        if source == param["in"] and keys == [param["name"]]:
            return param["schema"]
    return {}


def ask_for(loc):
    if loc == ["body", "error"]:
        return "请补充接口实际返回的报错内容，作为请求体中的 error。"
    if loc == ["path", "order_id"]:
        return "请提供真实订单编号，确认后再填写到路径中。"
    return "请提供这个字段的实际值，并核对字段类型和取值范围。"


def propose(error, roots, operation):
    source, *keys = error.loc
    old = lookup(roots[source], keys)
    return propose_field(error, old, field_schema(operation, error.loc), roots)


def propose_field(error, old, schema, roots):
    """Apply the same rules to an imported request or one observed field."""
    loc, kind = error.loc, error.type
    source, *keys = loc
    constraints = {k: schema[k] for k in LIMITS if k in schema}
    item = {"target": loc, "type": kind, "action": "ask_user", "constraints": constraints,
            "instruction": ask_for(loc), "reason": "请核对原始 422 和对应接口的字段声明。"}
    if kind in RULE_TEXT:
        rule = rule_evidence(kind)
        item.update(reason=rule.content, rule_url=rule.source_url)
    if any(PRIVATE.search(re.sub(r"[-_.\s]", "", str(k))) for k in keys) or old == "[已隐藏]":
        item.update(state="hidden", action="check_request", instruction="敏感字段请在本机核对，不要填写真实凭据。")
        return item
    if old is UNKNOWN:
        item["state"] = "unknown"
        if source == "path":
            item["instruction"] = "请附上 OpenAPI 接口定义，确认路径参数的位置和真实值。"
        return item
    if old is ABSENT:
        item["state"] = "absent"
    elif isinstance(old, (dict, list)):
        item["state"] = "compound"
    else:
        item.update(state="found", old=old)

    # Do not guess a target when the reported failure conflicts with the sample.
    if (kind == "missing") != (old is ABSENT):
        item.update(action="check_request", instruction="请求与报错中的字段存在情况不一致，请确认来自同一次调用。")
        return item
    if old is ABSENT:
        if not keys or not isinstance(keys[-1], str) or not isinstance(lookup(roots[source], keys[:-1]), dict):
            item.update(action="check_request", instruction="请先检查父字段和数组下标，无法直接补入该值。")
        return item
    if item["state"] == "compound":
        item.update(action="check_request", instruction="请先核对对象或数组的结构，再修改对应的子字段。")
        return item

    validator = Draft202012Validator(schema)
    if schema and validator.is_valid(parameter_value(old, schema) if source != "body" else old):
        item.update(action="check_request", instruction="当前值已符合可见约束，请检查实际请求和自定义校验规则。")
        return item

    if source == "path" and len(keys) == 1 and kind == "int_parsing" and schema.get("type") == "integer":
        same_name = roots["query"].get(keys[0]) if isinstance(roots["query"], dict) else None
        if (isinstance(same_name, str) and re.fullmatch(r"[+-]?[0-9]{1,64}", same_name)
                and validator.is_valid(int(same_name))):
            item.update(action="confirm_candidate", candidate=same_name,
                        instruction="查询参数里有同名整数，不能代替路径值。请确认这是否是正确编号。")
    elif source == "body" and kind == "string_type" and type(old) in (int, float):
        text = str(old)
        if validator.is_valid(text):
            item.update(action="confirm_candidate", candidate=text,
                        instruction="保留数字内容，改为 JSON 字符串。请确认格式符合业务要求。")
    return item


def choose_actions(items, complete):
    # Do not send identifiers, input values, URI, headers, full schema or note text.
    choices = []
    for index, item in enumerate(items):
        allowed = [item["action"]]
        if item["action"] == "confirm_candidate":
            allowed.append("ask_user")
        if "check_request" not in allowed:
            allowed.append("check_request")
        choices.append({"index": index, "location": item["target"][0],
                        "type": item["type"] if item["type"] in RULE_TEXT else "unknown",
                        "state": item["state"], "constraints": item["constraints"],
                        "rule": item["reason"], "options": allowed})
    payload = json.dumps(choices, ensure_ascii=False)
    if len(payload) > 6000:
        raise ValueError("字段摘要过长")
    result = complete([
        {"role": "system", "content": (
            '你是 FastAPI 排障助手。每项从 options 选择一个 action，不生成字段值。'
            '有可供用户确认的候选值选 confirm_candidate，缺业务值选 ask_user，信息矛盾选 check_request。'
            '按输入顺序仅返回 JSON，例如 {"suggestions":[{"index":0,"action":"ask_user"}]}。')},
        {"role": "user", "content": payload},
    ])
    if result.get("finish_reason") == "length":
        raise ValueError("回答不完整")
    decisions = Decisions.model_validate_json(result["answer"]).suggestions
    if len(decisions) != len(choices) or any(
        d.index != c["index"] or d.action not in c["options"] for d, c in zip(decisions, choices)
    ):
        raise ValueError("模型选择无效")
    for item, decision in zip(items, decisions):
        if item["action"] != decision.action:
            item.pop("candidate", None)
            item["action"] = decision.action
            item["instruction"] = (ask_for(item["target"]) if decision.action == "ask_user"
                                   else "请核对这条 422 和原始请求，再确认字段定义。")


def suggest_repairs(data: RepairInput, complete):
    operation, paths, skipped = {}, UNKNOWN, []
    if data.document is not None:
        if not data.method or not data.path:
            raise ValueError("请同时提供请求方法和路径。")
        operation, paths, skipped = read_operation(ContractInput(
            document=data.document, method=data.method, path=data.path))
    supplied = data.model_fields_set
    roots = {"path": paths, "query": data.query if "query" in supplied else UNKNOWN,
             "body": data.body if "body" in supplied else UNKNOWN}
    items = [propose(error, roots, operation) for error in data.detail]
    result = {"mode":"local", "endpoint":operation.get("endpoint"), "skipped":skipped,
              "suggestions":items}
    if data.use_model:
        try:
            choose_actions(items, complete)
            result["mode"] = "model"
        except (HTTPException, ValueError):
            result.update(mode="fallback", warning="模型不可用或建议未通过检查，已保留本地建议。")
    return result
