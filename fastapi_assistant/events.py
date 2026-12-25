"""Allowlisted, bounded validation metadata shared by the SDK and the local inbox."""
import re
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .safety import is_private_key, non_null, safe_limits as limits

MAX_BYTES = 32_768


def safe_key(key):
    if type(key) is int:
        return 0 <= key <= 1_000_000
    return (isinstance(key, str) and re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]{0,63}", key)
            and not is_private_key(key))


def safe_value(value):
    # Even an explicitly allowed field cannot include arbitrary free text or containers.
    if type(value) is str and re.fullmatch(r"[A-Za-z_][a-zA-Z_-]{0,15}|[+-]?[0-9]{1,10}", value):
        return value if not is_private_key(value) else None
    if type(value) in (int, float) and abs(value) < 10**10:
        return value
    return None


class FieldError(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    loc: list[str | int] = Field(min_length=1, max_length=16)
    type: str = Field(pattern=r"^[a-z][a-z_0-9]{0,63}$")
    constraints: dict[str, str | int | float]
    value: str | int | float | None = None
    query_candidate: str | None = None

    @model_validator(mode="after")
    def verify(self):
        if (self.loc[0] not in ("path", "query", "body") or not all(map(safe_key, self.loc[1:]))
                or limits(self.constraints) != self.constraints or safe_value(self.value) != self.value):
            raise ValueError("Unsafe diagnostic data")
        if self.query_candidate is not None and (
            self.loc[0] != "path" or len(self.loc) != 2 or self.type != "int_parsing"
            or not re.fullmatch(r"[+-]?[0-9]{1,10}", self.query_candidate)
        ):
            raise ValueError("Invalid query candidate")
        return self


class Diagnostic(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    diagnostic_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
    route: str = Field(max_length=512, pattern=r"^/[a-zA-Z0-9_./{}~-]*$")
    errors: list[FieldError] = Field(min_length=1, max_length=20)

    @field_validator("route")
    @classmethod
    def no_private_routes(cls, value):
        if value.startswith("//") or any(not safe_key(name) for name in re.findall(r"\{(.*?)\}", value)):
            raise ValueError("Unsafe route")
        return value


def field_schema(document, operation, loc):
    """Read local refs only. Never copy descriptions, defaults, examples or a whole spec."""
    def resolve(schema):
        for _ in range(8):
            ref = schema.get("$ref")
            if not ref:
                branch = non_null(schema)
                if branch is schema:
                    return schema
                schema = branch
                continue
            if not isinstance(ref, str) or not ref.startswith("#/components/schemas/"):
                return {}
            schema = document.get("components", {}).get("schemas", {}).get(ref.split("/")[-1], {})
        return {}

    source, *keys = loc
    if not keys:
        return {}
    if source != "body":
        for param in operation.get("parameters", []):
            if param.get("in") == source and keys == [param.get("name")]:
                return resolve(param.get("schema", {}))
        return {}
    content = operation.get("requestBody", {}).get("content", {})
    schema = resolve(content.get("application/json", {}).get("schema", {}))
    for key in keys:
        child = schema.get("items") if type(key) is int else schema.get("properties", {}).get(key)
        if child is None:
            # A dictionary key supplied by a client must not become a field name.
            return None
        schema = resolve(child)
    return schema


def extract(request, exception, allowed):
    """Keep only simple, safe data. The queue never holds a request or exception."""
    route = request.scope["route"].path_format
    errors = []
    for error in exception.errors()[:20]:
        loc = list(error.get("loc", ()))
        kind = error.get("type", "")
        if kind == "json_invalid":
            # Discard the offset and the invalid content, even with a value allowlist.
            loc = ["body"]
        if (not loc or loc[0] not in ("path", "query", "body") or len(loc) > 16
                or kind == "extra_forbidden" or not all(map(safe_key, loc[1:]))):
            continue
        value = candidate = None
        if len(loc) > 1 and ".".join(map(str, loc)) in allowed and kind != "missing":
            value = safe_value(error.get("input"))
        if len(loc) == 2 and loc[0] == "path" and kind == "int_parsing" and f"query.{loc[1]}" in allowed:
            values = request.query_params.getlist(loc[1])
            if len(values) == 1 and re.fullmatch(r"[+-]?[0-9]{1,10}", values[0]):
                candidate = values[0]
        errors.append(FieldError(loc=loc, type=kind, value=value,
                                 query_candidate=candidate, constraints={}))
    if errors:
        return Diagnostic(method=request.method, route=route, errors=errors)


def attach_limits(event, document):
    operation = document.get("paths", {}).get(event.route, {}).get(event.method.lower(), {})
    keep = []
    for issue in event.errors:
        schema = field_schema(document, operation, issue.loc)
        if schema is not None:
            issue.constraints = limits(schema)
            keep.append(issue)
    if not keep:
        return None
    event.errors = keep
    if len(event.model_dump_json().encode()) <= MAX_BYTES:
        return event
