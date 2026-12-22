import json


LOCATIONS = {
    "body": "request body Pydantic model",
    "query": "query parameters",
    "path": "path parameters",
}
ERRORS = {
    "missing": "required fields optional default value",
    "string_type": "string type validation expected str",
    "int_type": "integer type validation expected int",
    "int_parsing": "integer type conversion invalid integer value",
}


def parse_validation_errors(raw_input, *, require_all=False):
    """Read structured FastAPI errors and keep the full location of each item."""
    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []

    details = payload.get("detail")
    items = details if isinstance(details, list) else [payload]
    errors = []
    for item in items:
        if not isinstance(item, dict):
            continue
        loc = item.get("loc")
        if not isinstance(loc, list) or not loc or not all(type(part) in (str, int) for part in loc):
            continue
        if loc[0] in LOCATIONS and isinstance(item.get("type"), str):
            errors.append(item)
    if require_all and len(errors) != len(items):
        return []
    return errors


def build_search_query(raw_input):
    """Use the first recognized location and type in a FastAPI error response."""
    for error in parse_validation_errors(raw_input):
        source = error["loc"][0]
        error_type = error["type"]
        if error_type in ERRORS:
            return query_for(source, error_type)
    return raw_input


def query_for(source, error_type):
    if source == "body" and error_type == "missing":
        return "Pydantic BaseModel create request body data model required fields optional default value None"
    return f"FastAPI {LOCATIONS[source]} {ERRORS[error_type]}"


# V1's single-query function above stays available for the historical control.
MAX_SEARCHES = 3


def search_targets(raw_input):
    """Group repeated fields by rule. Input order should not decide which rule wins."""
    pairs = {(e["loc"][0], e["type"]) for e in parse_validation_errors(raw_input)}
    return sorted(pairs, key=lambda pair: (pair[1] not in RULES, pair))[:MAX_SEARCHES]


# Local Chinese summaries of the named Pydantic v2 validation error sections.
# https://docs.pydantic.dev/latest/errors/validation_errors/
RULES = {
    "missing": "输入中缺少必填项。检查字段是否存在、层级和名称是否正确。",
    "string_type": "输入的类型不符合字符串字段的要求。",
    "int_type": "输入类型不适用于整数字段，例如不能把对象作为整数。",
    "int_parsing": "输入值无法解析为整数，例如非数字文本。",
    "float_parsing": "输入文本无法解析为浮点数。",
    "bool_parsing": "字符串无法转换成布尔值。",
    "list_type": "字段要求列表，传入的数据类型不符合要求。",
    "greater_than_equal": "数值低于 ge 指定的下限，等于下限符合这一约束。",
    "less_than_equal": "数值高于 le 指定的上限，等于上限符合这一约束。",
    "string_too_short": "字符串长度未达到 min_length 指定的下限。",
    "extra_forbidden": "模型禁止额外字段，输入却包含未声明的字段。",
}


def build_search_queries(raw_input):
    queries = []
    for source, kind in search_targets(raw_input):
        if kind in ERRORS:
            queries.append(query_for(source, kind))
        else:
            queries.append(f"FastAPI {LOCATIONS[source]} validation {kind}")
    return queries or [raw_input]


def describe_errors(raw_input):
    diagnostics = []
    for error in parse_validation_errors(raw_input):
        loc = error["loc"]
        path = loc[0]
        for part in loc[1:]:
            path += f"[{part}]" if isinstance(part, int) else f".{part}"
        summary = f"字段 {path} 校验失败，错误类型为 {error['type']}。"
        if error["type"] == "missing":
            summary = f"缺少必填字段 {path}。"
            if loc[0] == "body" and len(loc) > 2 and isinstance(error.get("input"), dict):
                summary += "这项 input 指向校验到的局部对象，loc 的最后一段才是缺失的字段。"
        diagnostics.append({"loc": loc, "type": error["type"], "summary": summary})
    return diagnostics
