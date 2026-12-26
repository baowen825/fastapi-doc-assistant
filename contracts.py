"""Read one OpenAPI 3 operation, keeping only supported local constraints."""
import json
import re
from urllib.parse import unquote

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field


class ContractInput(BaseModel):
    document: dict
    method: str = Field(max_length=12)
    path: str = Field(min_length=1, max_length=1024)


class RequestSample(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: dict = Field(default_factory=dict)
    headers: dict = Field(default_factory=dict)
    body: object = None


class CheckInput(BaseModel):
    contract: ContractInput
    request: RequestSample


def match_path(paths, path):
    """Prefer a literal path. Never treat a user string as an address to fetch."""
    if not path.startswith("/") or path.startswith("//") or "?" in path or "#" in path:
        raise ValueError("路径请填写 / 开头的路径，查询参数请单独填写。")
    if path in paths:
        return path, {}
    matches = []
    for template in paths:
        if not template.startswith("/"):
            continue
        parts, actual = template.split("/"), path.split("/")
        if len(parts) != len(actual):
            continue
        values = {}
        for expected, value in zip(parts, actual):
            if re.fullmatch(r"\{[^{}]+\}", expected) and value:
                values[expected[1:-1]] = unquote(value)
            elif value != expected:
                break
        else:
            matches.append((template, values))
    if len(matches) != 1:
        raise ValueError("找不到唯一匹配的路径，请对照 OpenAPI 的 paths。")
    return matches[0]


# Only these keywords reach the JSON Schema validator. No remote references or regex.
SCALAR = {"type", "enum", "const", "minimum", "maximum", "exclusiveMinimum",
          "exclusiveMaximum", "multipleOf", "minLength", "maxLength", "minItems",
          "maxItems", "required", "minProperties", "maxProperties"}
META = {"description", "title", "example", "examples", "default", "deprecated",
        "nullable", "properties", "items", "anyOf", "additionalProperties"}


class Reader:
    def __init__(self, doc):
        self.doc = doc
        self.nodes = 0
        self.skipped = set()

    def resolve(self, obj):
        seen = set()
        if not isinstance(obj, dict):
            raise ValueError("接口定义中的节点应为对象。")
        while "$ref" in obj:
            ref = obj["$ref"]
            if not isinstance(ref, str) or not ref.startswith("#/components/"):
                raise ValueError("仅接受文件内 #/components/ 开头的引用。")
            if ref in seen or len(seen) >= 12:
                raise ValueError("引用出现循环或层级过深。")
            seen.add(ref)
            if set(obj) - {"$ref", "summary", "description"}:
                raise ValueError("暂不支持带额外约束的 $ref。")
            obj = self.doc
            for token in ref[2:].split("/"):
                obj = obj.get(token.replace("~1", "/").replace("~0", "~"))
                if not isinstance(obj, dict):
                    raise ValueError("找不到被引用的组件。")
        return obj

    def schema(self, raw, depth=0):
        self.nodes += 1
        if depth > 12 or self.nodes > 400:
            raise ValueError("接口结构过深或有循环引用，请缩小接口定义。")
        src = self.resolve(raw)
        self.skipped.update(set(src) - SCALAR - META)
        result = {k: v for k, v in src.items() if k in SCALAR}
        if "properties" in src:
            result["properties"] = {k: self.schema(v, depth+1) for k, v in src["properties"].items()}
        if "items" in src:
            result["items"] = self.schema(src["items"], depth+1)
        if "additionalProperties" in src:
            extra = src["additionalProperties"]
            result["additionalProperties"] = extra if isinstance(extra, bool) else self.schema(extra, depth+1)
        if "anyOf" in src:
            result["anyOf"] = [self.schema(s, depth+1) for s in src["anyOf"]]
        if src.get("nullable"):
            result = {"anyOf": [result, {"type":"null"}]}
        return result


def _operation(spec):
    doc = spec.document
    if len(json.dumps(doc, ensure_ascii=False)) > 1_000_000:
        raise ValueError("接口文件超过 100 万字符，请只保留有关接口和组件。")
    if not str(doc.get("openapi", "")).startswith("3."):
        raise ValueError("需要 OpenAPI 3.x 的 JSON 文件。")
    paths = doc["paths"]
    path, actual = match_path(paths, spec.path)
    method = spec.method.lower()
    group = paths[path]
    if method not in {"get","post","put","patch","delete","head","options","trace"} or method not in group:
        raise ValueError("路径存在，但找不到所选请求方法。")
    operation = group[method]
    reader = Reader(doc)
    params = {}
    for item in group.get("parameters", []) + operation.get("parameters", []):
        param = reader.resolve(item)
        where, name = param["in"], param["name"]
        if where not in {"header","query","path"} or "schema" not in param:
            reader.skipped.add(str(where) + " 参数")
            continue
        params[(where, name)] = {"in":where, "name":name,
            "required": where=="path" or bool(param.get("required")),
            "schema":reader.schema(param["schema"])}
    selected = {"endpoint":method.upper()+" "+path, "parameters":list(params.values())}
    if "requestBody" in operation:
        body = reader.resolve(operation["requestBody"])
        schema = body["content"].get("application/json", {}).get("schema")
        if schema is None:
            raise ValueError("当前仅校验 application/json 请求体。")
        selected["body"] = {"required":bool(body.get("required")), "schema":reader.schema(schema)}
    for node in [*params.values(), *([selected["body"]] if "body" in selected else [])]:
        Draft202012Validator.check_schema(node["schema"])
    if len(json.dumps(selected, ensure_ascii=False)) > 64000:
        raise ValueError("单个接口约束过多，请精简后重试。")
    return selected, actual, sorted(reader.skipped)


def read_operation(spec):
    try:
        return _operation(spec)
    except (KeyError, TypeError, AttributeError, SchemaError, RecursionError) as exc:
        raise ValueError("接口定义不完整或含不支持的结构，请检查 paths 和 schema。") from exc


def parameter_value(value, schema):
    """Only coerce primitive URL/header strings. JSON body types remain strict."""
    if not isinstance(value, str):
        return value
    kind = schema.get("type")
    if kind == "integer" and re.fullmatch(r"[+-]?[0-9]+", value) and len(value) < 256:
        return int(value)
    if kind == "number" and re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", value):
        import math
        number = float(value)
        return number if math.isfinite(number) else value
    if kind == "boolean" and value.lower() in {"true","false","1","0"}:
        return value.lower() in {"true","1"}
    return value


class IssueLimit(ValueError):
    pass


def validate_sample(spec: ContractInput, sample: RequestSample, *, skip_headers=False,
                    include_locations=False):
    op, path, skipped = read_operation(spec)
    supplied = {"path":path, "query":sample.query,
                "header":{key.lower():val for key,val in sample.headers.items()}}
    issues = []
    required = set()

    def record(loc, rule, expected):
        if rule == "required":
            if loc in required:
                return
            required.add(loc)
        if len(issues) >= 100:
            raise IssueLimit("错误过多，请分批检查。")
        field = loc[0] + "".join(f"[{i}]" if type(i) is int else "." + i for i in loc[1:])
        issue = {"field": field, "rule": rule, "expected": expected}
        if include_locations:
            issue["loc"] = loc
        issues.append(issue)

    def check(prefix, value, schema):
        for err in Draft202012Validator(schema).iter_errors(value):
            loc = (*prefix, *err.path)
            if err.validator == "additionalProperties" and err.validator_value is False:
                for key in sorted(err.instance.keys() - err.schema.get("properties", {}).keys()):
                    record((*loc, key), "additionalProperties", False)
            elif err.validator == "required":
                for k in err.validator_value:
                    if k not in err.instance:
                        record((*loc, k), "required", True)
            else:
                record(loc, err.validator, err.validator_value)

    for param in op["parameters"]:
        where, key = param["in"], param["name"]
        field = (where, key)
        if where == "header":
            if skip_headers:
                if "请求头" not in skipped:
                    skipped.append("请求头")
                continue
            key = key.lower()
        if key not in supplied[where]:
            if param["required"]:
                record(field, "required", True)
        else:
            check(field, parameter_value(supplied[where][key], param["schema"]), param["schema"])
    if "body" in op:
        if "body" in sample.model_fields_set:
            check(("body",), sample.body, op["body"]["schema"])
        elif op["body"]["required"]:
            record(("body",), "required", True)
    elif "body" in sample.model_fields_set:
        skipped.append("未声明请求体")
    status = "invalid" if issues else "partial" if skipped else "passed"
    return {"endpoint":op["endpoint"], "status":status, "issues":issues, "skipped":skipped}
