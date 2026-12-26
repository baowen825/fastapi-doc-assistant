"""Closed workflow inputs. Digests bind values without serializing them to a graph."""
from hashlib import sha256
import json
from typing import Annotated

from fastapi import HTTPException, Request
from pydantic import Field, model_validator

from preview_protocol import PreviewInput
from repair import StrictModel
from tool_protocol import _body

Key = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{16,128}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Version = Annotated[int, Field(ge=1, le=2**31-1)]
LIMIT = 2 * 1024 * 1024


def digest(*parts):
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def binding(salt, data):
    # exclude_unset preserves unknown query/body vs {} / null. Normalize envelope defaults.
    original = data.original.model_dump(exclude_unset=True, exclude={"use_model"})
    drafts = sorted((d.error_index, d.value) for d in data.drafts)
    return digest(salt, "preview-v1", original, drafts, data.demo)


class Sample(StrictModel):
    input: PreviewInput

    @model_validator(mode="after")
    def local_only(self):
        if self.input.original.use_model:
            raise ValueError("unexpected model flag")
        return self


class Start(Sample):
    idempotency_key: Key
    confirm_evidence_cloud: bool = False


class Rebind(Sample):
    expected_version: Version
    expected_revision: Digest


class Approval(StrictModel):
    error_index: int = Field(ge=1, le=20)
    confirmed: bool


class Resume(Rebind):
    idempotency_key: Key
    approvals: list[Approval] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def explicit(self):
        if (not all(item.confirmed is True for item in self.approvals)
                or len({item.error_index for item in self.approvals}) != len(self.approvals)):
            raise ValueError("invalid selection")
        return self


class Cancel(StrictModel):
    expected_version: Version
    idempotency_key: Key


def body(schema):
    async def parse(request: Request):
        return await _body(request, schema, max_bytes=1024 if schema is Cancel else LIMIT,
                           label="工作流", started_attr="workflow_started")
    return parse


def schema_for(schema):
    root = schema.model_json_schema()
    definitions = root.pop("$defs", {})

    def expand(node):
        if isinstance(node, list):
            return [expand(v) for v in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return expand(definitions[node["$ref"].rsplit("/", 1)[1]])
        return {k: expand(v) for k, v in node.items()}

    return {"requestBody": {"required": True, "content": {"application/json": {"schema": expand(root)}}}}


def reject(code):
    raise HTTPException(code, {
        403: "请从同一受信任的工作台访问。",
        404: "工作流不存在。",
        409: "状态、输入或确认版本已变化，请刷新核对。",
        410: "工作流已过期。",
        422: "请核对输入和逐项确认内容。",
        429: "本机工作流繁忙，请稍后再试。",
        503: "本机工作流暂不可用。",
    }[code])
