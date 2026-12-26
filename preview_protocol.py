"""Closed V2.5.4 wire formats. A selector can choose operations, never supply values."""
import math
from typing import Literal, get_args

from fastapi import Request
from pydantic import Field, field_validator, model_validator

from repair import RepairInput, StrictModel
from tool_protocol import _body, strict_json_loads

Op = Literal["use_same_name_query", "stringify_number", "ask_user", "check_request"]
Code = Literal["type", "required", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
               "minLength", "maxLength", "minItems", "maxItems", "multipleOf", "enum", "const",
               "additionalProperties"]
CODES = frozenset(get_args(Code))


class Indexed(StrictModel):
    error_index: int = Field(ge=1, le=20)


class Draft(Indexed):
    value: str | int | float | bool

    @field_validator("value")
    @classmethod
    def scalar(cls, value):
        if isinstance(value, str) and (not value.strip() or value.strip() == "[已隐藏]" or len(value) > 4000):
            raise ValueError("invalid text")
        if type(value) is int and abs(value) > 10**15 or type(value) is float and not math.isfinite(value):
            raise ValueError("invalid number")
        return value


class PreviewInput(StrictModel):
    original: RepairInput
    drafts: list[Draft] = Field(default_factory=list, max_length=20)
    demo: bool = False

    @model_validator(mode="after")
    def check_indices(self):
        indices = {d.error_index for d in self.drafts}
        if len(indices) != len(self.drafts) or any(i > len(self.original.detail) for i in indices):
            raise ValueError("invalid draft index")
        return self


async def preview_body(request: Request):
    return await _body(request, PreviewInput, max_bytes=2 * 1024 * 1024,
                       label="本地预演", started_attr="preview_started")


def preview_request_schema():
    # The raw-body dependency bypasses FastAPI's schema discovery. Inline our own acyclic
    # request schema so it works even when the legacy routes are not registered.
    schema = PreviewInput.model_json_schema()
    definitions = schema.pop("$defs", {})

    def inline(node):
        if isinstance(node, list):
            return [inline(value) for value in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return inline(definitions[node["$ref"].rsplit("/", 1)[1]])
        return {key: inline(value) for key, value in node.items()}

    return {"requestBody": {"required": True, "content": {"application/json": {"schema": inline(schema)}}}}


class Decision(Indexed):
    op: Op


class Decisions(StrictModel):
    decisions: list[Decision] = Field(min_length=1, max_length=20)


class SelectorReply(StrictModel):
    finish_reason: Literal["stop"]
    content: str = Field(min_length=1, max_length=4096)


def parse_decisions(reply, allowed_ops):
    envelope = SelectorReply.model_validate(reply)
    rows = Decisions.model_validate(strict_json_loads(envelope.content)).decisions
    if len(rows) != len(allowed_ops) or {row.error_index for row in rows} != set(allowed_ops):
        raise ValueError("missing or duplicate decision")
    if any(row.op not in allowed_ops[row.error_index] for row in rows):
        raise ValueError("operation outside scope")
    return {row.error_index: row.op for row in rows}


class Check(StrictModel):
    static: Literal["passed", "invalid", "partial"]
    demo: Literal["not_run", "200", "422"]
    issues: int = Field(ge=0, le=100)


class Step(Indexed):
    op: Op | Literal["user_draft"]
    new_codes: list[Code]


class Round(StrictModel):
    n: Literal[1, 2]
    check: Check
    steps: list[Step] = Field(min_length=1, max_length=20)


class Option(Indexed):
    editable: bool
    allowed_ops: list[Op]
    recommended: Op | Literal["user_draft"] | None = None


class Review(StrictModel):
    baseline: Check | None = None
    recommended_round: Literal[1, 2] | None = None
    items: list[Option] = Field(default_factory=list, max_length=20)


class Usage(StrictModel):
    baseline_checks: int = Field(default=0, ge=0, le=1)
    preview_checks: int = Field(default=0, ge=0, le=2)
    selector_calls: int = Field(default=0, ge=0, le=2)


class PreviewResult(StrictModel):
    status: Literal["review", "clarify", "local", "fallback"]
    rounds: list[Round] = Field(max_length=2)
    stop_reason: Literal["passed", "incomplete_sample", "no_contract", "needs_input", "hidden",
                         "check_request", "route_changed", "partial", "source_conflict",
                         "issue_limit", "unsupported_rule", "baseline_mismatch", "no_new_evidence",
                         "no_alternative", "no_improvement", "improved", "timeout", "unavailable",
                         "protocol", "budget", "invalid_demo"]
    review: Review
    usage: Usage
