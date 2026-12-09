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


def parse_validation_errors(raw_input):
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
    return errors


def build_search_query(raw_input):
    """Use the first recognized location and type in a FastAPI error response."""
    for error in parse_validation_errors(raw_input):
        source = error["loc"][0]
        error_type = error["type"]
        error_words = ERRORS.get(error_type)
        if not error_words:
            continue
        if source == "body" and error_type == "missing":
            return "Pydantic BaseModel create request body data model required fields optional default value None"
        return f"FastAPI {LOCATIONS[source]} {error_words}"

    return raw_input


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
