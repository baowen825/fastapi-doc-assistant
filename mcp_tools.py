"""Read-only adapters. Only the final, explicitly projected models cross stdio."""
import json
import math
import re
from dataclasses import dataclass
from typing import Annotated, Callable, Literal, get_args

from pydantic import ConfigDict, Field, ValidationError, field_validator, model_validator

from contracts import ContractInput, IssueLimit, RequestSample, read_operation, validate_sample
from fastapi_assistant.safety import is_private_key, non_null, safe_limits
from repair import Action, RepairInput, StrictModel, field_schema, lookup, suggest_repairs
from retrieval import RULE_TEXT, retrieve_evidence, retrieve_for_error

# Match the full official section identity. Neither index prose nor metadata is trusted.
SECTIONS = {
    "body": {
        "request-body": "请求体承载客户端发送的数据。",
        "import-pydantics-basemodel": "可用 Pydantic BaseModel 定义请求体。",
        "create-your-data-model": "模型中没有默认值的字段通常需要提供。",
        "declare-it-as-a-parameter": "在接口参数中声明请求体模型。",
        "results": "FastAPI 解析请求体并按声明校验。",
        "automatic-docs": "请求体模型会反映在接口文档中。",
        "editor-support": "模型的类型提示可辅助编辑器补全。",
        "use-the-model": "通过模型属性访问已解析的字段。",
        "request-body-path-parameters": "路径参数和请求体可以同时声明。",
        "request-body-path-query-parameters": "核对路径、查询和请求体各自的参数位置。",
        "without-pydantic": "直接读取请求时应自行核对校验覆盖范围。",
    },
    "query-params": {
        "query-parameters": "查询参数来自请求地址中的查询部分。",
        "defaults": "缺省查询参数可使用声明的默认值。",
        "optional-parameters": "可用默认值声明可省略的查询参数。",
        "query-parameter-type-conversion": "查询文本可能在运行期按参数类型转换。",
        "multiple-path-and-query-parameters": "路径和查询参数按声明的名称区分。",
        "required-query-parameters": "没有默认值的必填查询参数需要提供。",
    },
    "handling-errors": {
        "handling-errors": "接口可以通过 HTTP 错误响应说明异常。",
        "use-httpexception": "抛出 HTTPException 可提前终止请求处理。",
        "add-custom-headers": "异常响应可以附加自定义响应头。",
        "install-custom-exception-handlers": "可为特定异常类型注册处理函数。",
        "override-the-default-exception-handlers": "自定义异常处理可能改变默认校验错误格式。",
    },
}
DOCS = {f"https://fastapi.tiangolo.com/tutorial/{page}/#{anchor}": (anchor, summary)
        for page, sections in SECTIONS.items() for anchor, summary in sections.items()}
NOTICE = "严格 JSON 检查与运行期隐式强转可能存在差异，以复测为准"
Area = Literal["path", "query", "body", "header"]
Key = Annotated[str, Field(min_length=1, max_length=64)]
ErrorType = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_]{1,100}$")]
Segment = Key | Annotated[int, Field(ge=0, le=1_000_000)]
Query = dict[Key, str | int | float | bool]
ErrorCode = Literal["invalid_input", "too_large", "unsafe_input", "unsupported_ref", "limit", "internal"]


class Rejected(Exception):
    def __init__(self, code: ErrorCode):
        self.code = code


class Detail(StrictModel):
    loc: list[Segment] = Field(min_length=1, max_length=16)
    type: ErrorType

    @field_validator("loc")
    @classmethod
    def location(cls, loc):
        if loc[0] not in get_args(Area):
            raise ValueError
        if loc[0] == "header" and (len(loc) != 2 or not isinstance(loc[1], str)):
            raise ValueError
        return loc


class Diagnosis(StrictModel):
    detail: list[Detail] = Field(min_length=1, max_length=20)


class Search(StrictModel):
    model_config = ConfigDict(json_schema_extra={"oneOf": [
        {"required": ["question"], "maxProperties": 1},
        {"required": ["location", "error_type"], "maxProperties": 2},
    ]})
    question: str = Field(default_factory=str, min_length=1, max_length=500)
    location: Area = Field(default_factory=lambda: "body")
    error_type: ErrorType = Field(default_factory=lambda: "unknown")

    @model_validator(mode="after")
    def exclusive(self):
        if self.model_fields_set not in ({"question"}, {"location", "error_type"}):
            raise ValueError
        if "question" in self.model_fields_set:
            if not self.question.strip():
                raise ValueError
            if re.search(r"(?i)://|^\s*[\[{]|authorization\s*:|bearer\s+|\bcurl\s", self.question):
                raise Rejected("unsafe_input")
        return self


class Contract(StrictModel):
    document: dict
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
    path: str = Field(min_length=1, max_length=1024, pattern=r"^/[^?#\s\\]*$")

    @field_validator("path")
    @classmethod
    def local(cls, path):
        if path.startswith("//"):
            raise Rejected("unsafe_input")
        return path


class Sample(StrictModel):
    query: Query = Field(default_factory=dict)
    body: object = None


class WithHeaders(Sample):
    headers: dict[Key, str] = Field(default_factory=dict)

    @field_validator("headers")
    @classmethod
    def safe_headers(cls, headers):
        if any(is_private_key(name) or re.search(r"(?i)\b(?:bearer|basic)\s+", value)
               for name, value in headers.items()):
            raise Rejected("unsafe_input")
        if len({name.lower() for name in headers}) != len(headers):
            raise ValueError
        return headers


class Check(StrictModel):
    contract: Contract
    request: WithHeaders


class Repair(Diagnosis, Sample):
    contract: Contract | None = None


class Result(StrictModel):
    status: Literal["ok", "partial", "degraded", "empty", "unavailable", "clarify"] = "ok"
    skipped: list[str] = Field(default_factory=list)
    verified: list = Field(default_factory=list, max_length=0)


class Position(StrictModel):
    index: int
    loc: list[str | int]
    hidden: bool


class Fact(Position):
    code: str


class Findings(Result):
    facts: list[Fact]
    inferences: list[dict[str, int | str]]


class EvidenceRef(StrictModel):
    ref: int
    kind: Literal["official_doc", "error_rule"]
    code: str
    summary: str


class EvidenceResult(Result):
    route: Literal["rules", "mixed", "hybrid", "clarify"]
    chunks_state: Literal["ok", "missing", "error"]
    inferences: list[EvidenceRef]


class Issue(Position):
    rule: str
    limits: dict[str, int | float | str]


class Coercion(StrictModel):
    index: int
    loc: list[str | int]
    code: Literal["possible"] = "possible"
    retest_required: Literal[True] = True


class Checked(Result):
    static_status: Literal["invalid", "partial", "passed"]
    issues: list[Issue]
    coercion: list[Coercion]
    notice: str | None = None


class Suggestion(Fact):
    state: Literal["found", "hidden", "unknown", "compound", "absent"]
    action: Action
    limits: dict[str, int | float | str]


class Candidate(StrictModel):
    index: int
    kind: Literal["same_name_query", "stringify_number"]


class Repairs(Result):
    suggestions: list[Suggestion]
    candidates: list[Candidate]


def sanitize_loc(loc, value=None):
    """Only structural field names, never addresses, free text or credential names."""
    hidden = value == "[已隐藏]" or any(
        isinstance(k, str) and (is_private_key(k) or not re.fullmatch(r"[\w+-]{1,64}", k))
        for k in loc[1:]
    )
    return {"loc": [loc[0], "[hidden]"] if hidden else list(loc), "hidden": hidden}


def known(code):
    return code if code in RULE_TEXT else "unknown"


def diagnose_validation_error(data: Diagnosis):
    facts, rules = [], []
    for index, error in enumerate(data.detail, 1):
        facts.append(Fact(index=index, code=known(error.type), **sanitize_loc(error.loc)))
        if error.type in RULE_TEXT:
            rules.append({"index": index, "summary": RULE_TEXT[error.type]})
    return Findings(facts=facts, inferences=rules)


def search_validation_evidence(data: Search):
    if data.question:
        found = retrieve_evidence(data.question, allow_vectors=False)
    elif data.location == "header":
        # Header errors only share the generic rule, never body/query documentation.
        if data.error_type not in RULE_TEXT:
            return EvidenceResult(status="empty", route="rules", chunks_state="ok", inferences=[])
        found = retrieve_evidence(data.error_type, allow_vectors=False)
    else:
        found = retrieve_for_error(data.location, data.error_type, allow_vectors=False)
    refs = []
    for row in found.items:
        if row.source_type == "error_rule" and row.id.startswith("rule:"):
            code = row.id.removeprefix("rule:")
            if code not in RULE_TEXT:
                continue
            summary = RULE_TEXT[code]
        elif row.source_type == "official_doc" and row.source_url in DOCS:
            code, summary = DOCS[row.source_url]
        else:
            continue
        refs.append(EvidenceRef(ref=len(refs) + 1, kind=row.source_type, code=code, summary=summary))
        if len(refs) == 3:
            break
    status = found.status
    if found.route == "clarify":
        status = "clarify"
    elif not refs and found.chunks_state == "ok":
        status = "empty"
    return EvidenceResult(status=status, route=found.route, chunks_state=found.chunks_state,
                          inferences=refs, skipped=["vectors"] if found.degraded else [])


_BOOLEAN = {"true", "false", "1", "0", "yes", "no", "y", "n", "t", "f", "on", "off"}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def possible_coercion(schema, value):
    kind = non_null(schema).get("type")
    if kind == "boolean":
        return ((type(value) is int and value in (0, 1))
                or (isinstance(value, str) and value.lower() in _BOOLEAN))
    if kind == "integer":
        return (type(value) is bool
                or (type(value) is float and math.isfinite(value) and value.is_integer())
                or (isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]+(?:\.0+)?", value) is not None))
    if kind == "number":
        return (type(value) is bool or
                (isinstance(value, str) and _NUMBER.fullmatch(value) is not None
                 and math.isfinite(float(value))))
    return False


def skip_codes(skipped):
    # Unknown keywords and parameter names may themselves contain injected text.
    return {s if s in ("pattern", "format") else "unsupported_rule" for s in skipped}


def check_openapi_sample(data: Check):
    spec = ContractInput(**data.contract.model_dump())
    sample = RequestSample(**data.request.model_dump(exclude_unset=True))
    operation, paths, _ = read_operation(spec)
    result = validate_sample(spec, sample, include_locations=True)
    roots = {"path": paths, "body": sample.body, "query": sample.query,
             "header": {k.lower(): v for k, v in sample.headers.items()}}
    skipped = skip_codes(result["skipped"])
    issues, warnings = [], []
    for item in result["issues"]:
        area, *keys = loc = item["loc"]
        if area == "header" and is_private_key(keys[0]):
            skipped.add("sensitive_header")
            continue
        if area == "header":
            keys[0] = keys[0].lower()
        value = lookup(roots[area], keys)
        position = sanitize_loc(loc, value)
        schema = field_schema(operation, loc)
        index = len(issues) + 1
        issues.append(Issue(index=index, **position, rule=item["rule"],
                            limits={} if position["hidden"] else safe_limits(schema)))
        if (not position["hidden"] and item["rule"] == "type"
                and possible_coercion(schema, value)):
            warnings.append(Coercion(index=index, loc=position["loc"]))
    return Checked(status="partial" if skipped else "ok", skipped=sorted(skipped),
                   static_status="invalid" if issues else "partial" if skipped else "passed",
                   issues=issues, coercion=warnings, notice=NOTICE if warnings else None)


def suggest_field_repairs(data: Repair):
    # Keep 1-based caller indices separate from the compact repair input.
    positions = [i for i, e in enumerate(data.detail, 1) if e.loc[0] != "header"]
    skipped = {"header_repair"} if len(positions) != len(data.detail) else set()
    by_index = {}
    if positions:
        fields = data.model_dump(include={"query", "body"}, exclude_unset=True)
        if data.contract:
            fields.update(data.contract.model_dump())
        details = [data.detail[i - 1].model_dump() for i in positions]
        result = suggest_repairs(RepairInput(detail=details, use_model=False, **fields), None)
        skipped.update(skip_codes(result["skipped"]))
        by_index = dict(zip(positions, result["suggestions"], strict=True))

    suggestions, candidates = [], []
    for i, error in enumerate(data.detail, 1):
        item = by_index.get(i, {})
        position = sanitize_loc(error.loc, item.get("old"))
        if item.get("state") == "hidden":
            position = sanitize_loc(error.loc, "[已隐藏]")
        hidden = position["hidden"]
        action = "check_request" if hidden else item.get("action", "check_request")
        suggestions.append(Suggestion(index=i, code=known(error.type), **position,
                                      state="hidden" if hidden else item.get("state", "unknown"),
                                      action=action, limits={} if hidden else safe_limits(item.get("constraints"))))
        if action == "confirm_candidate":
            kind = "same_name_query" if error.loc[0] == "path" else "stringify_number"
            candidates.append(Candidate(index=i, kind=kind))
    return Repairs(status="partial" if skipped else "ok", skipped=sorted(skipped),
                   suggestions=suggestions, candidates=candidates)


@dataclass(frozen=True)
class Tool:
    inputs: type[StrictModel]
    outputs: type[Result]
    handler: Callable
    description: str


TOOLS = {t.handler.__name__: t for t in (
    Tool(Diagnosis, Findings, diagnose_validation_error, "定位脱敏 422 的事实，规则解释仅为推断。"),
    Tool(Search, EvidenceResult, search_validation_evidence, "按错误或问题查本地依据，仅供推断。"),
    Tool(Check, Checked, check_openapi_sample, "静态检查内联 OpenAPI 样本，提示可能的强转差异。"),
    Tool(Repair, Repairs, suggest_field_repairs, "列出待确认的候选来源，不生成或执行请求。"),
)}


def _check_tree(value, depth=0, *, sample=False):
    if depth > (12 if sample else 32):
        raise Rejected("too_large")
    if isinstance(value, dict):
        if sample and any(len(k) > 64 for k in value):
            raise Rejected("too_large")
        if "$ref" in value and not (isinstance(value["$ref"], str) and value["$ref"].startswith("#/components/")):
            raise Rejected("unsupported_ref")
        for child in value.values():
            _check_tree(child, depth + 1, sample=sample)
    elif isinstance(value, list):
        for child in value:
            _check_tree(child, depth + 1, sample=sample)
    elif sample and isinstance(value, str) and len(value) > 4000:
        raise Rejected("too_large")


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8"))


def execute(name, arguments):
    """Validate already decoded SDK arguments. Never expose input or exception text."""
    try:
        if not isinstance(arguments, dict):
            raise Rejected("invalid_input")
        _check_tree(arguments)
        if _size(arguments) > 2 * 1024 * 1024:
            raise Rejected("too_large")
        sample = arguments.get("request", {k: arguments[k] for k in ("body", "query") if k in arguments})
        if _size(sample) > 256 * 1024:
            raise Rejected("too_large")
        _check_tree(sample, sample=True)
        tool = TOOLS[name]
        data = tool.inputs.model_validate(arguments)
        result = tool.handler(data)
        return result.model_dump(mode="json", exclude_none=True)
    except Rejected as exc:
        return {"code": exc.code}
    except IssueLimit:
        return {"code": "limit"}
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        if any(e["type"] in ("string_too_long", "too_long") for e in errors):
            return {"code": "too_large"}
        return {"code": "invalid_input"}
    except (ValueError, TypeError, RecursionError):
        return {"code": "invalid_input"}
    except Exception:
        return {"code": "internal"}
