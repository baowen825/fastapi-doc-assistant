import os
import json
import logging
from time import perf_counter
from dotenv import load_dotenv
from openai import OpenAI, APITimeoutError, APIConnectionError, OpenAIError

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from case_history import router as case_router
from context_budget import prepare_context, build_messages
from contracts import ContractInput, CheckInput, read_operation, validate_sample
from order_demo import router as demo_router
from evidence import Evidence
from retrieval import CLARIFICATION, retrieve_evidence
from repair import RepairInput, suggest_repairs
from repair_copy import CopyInput, build_copy
from tool_calling import RepairLookup, explain_with_tool
from multi_tools import explain_with_tools
from tool_protocol import repair_body
from preview_protocol import PreviewInput, PreviewResult, preview_body, preview_request_schema
from repair_preview import InvalidPreview, preview_repairs
from workflow_api import router as workflow_router, workflow_lifespan

load_dotenv()
app = FastAPI(lifespan=workflow_lifespan)
app.include_router(workflow_router)
app.include_router(demo_router)
app.include_router(case_router)
logger = logging.getLogger("uvicorn.error")

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/ping")
def ping():
    return {"message": "pong"}


class QuestionInput(BaseModel):
    question: str


class RagQuestionInput(QuestionInput):
    use_error_hints: bool = False
    local_only: bool = False
    budget: int = Field(default=3000, ge=600, le=12000)
    contract: ContractInput | None = None


@app.post("/ask")
def ask_question(data: QuestionInput):
    return complete_answer([{"role": "user", "content": data.question}])


def complete_answer(messages):
    try:
        with OpenAI(
            api_key=os.getenv("DEEPSEEK_API_KEY"),
            base_url="https://api.deepseek.com",
            timeout=30.0,
            max_retries=0,
        ) as client:
            response = client.chat.completions.create(
                model="deepseek-flash",
                messages=messages,
                max_tokens=500,
                extra_body={"thinking": {"type": "disabled"}},
            )

        if not response.choices or not (response.choices[0].message.content or "").strip():
            raise HTTPException(status_code=502, detail="模型未返回回答，请稍后重试。")
        choice = response.choices[0]
        result = {"answer": choice.message.content}
        usage = getattr(response, "usage", None)
        if usage and type(getattr(usage, "prompt_tokens", None)) is int and type(usage.completion_tokens) is int:
            result["usage"] = {"prompt_tokens":usage.prompt_tokens,
                               "completion_tokens":usage.completion_tokens}
        if isinstance(choice.finish_reason, str):
            result["finish_reason"] = choice.finish_reason
        if choice.finish_reason == "length":
            result["answer"] += "\n\n⚠ 回答达到长度上限，末尾可能被截断，请按字段拆分后重试。"
        return result

    except APITimeoutError:
        raise HTTPException(
            status_code=504,
            detail="模型响应超时，请稍后重试",
        )

    except APIConnectionError:
        raise HTTPException(
            status_code=502,
            detail="暂时无法连接模型服务，请稍后重试",
        )

    except OpenAIError:
        raise HTTPException(
            status_code=502,
            detail="模型服务或密钥配置暂不可用，请改用本地分析。",
        ) from None


@app.post("/ask/repair")
def suggest_request_changes(data: RepairInput):
    try:
        return suggest_repairs(data, complete_answer)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/ask/repair/tool")
def explain_request(data: RepairLookup):
    # The older action selector must never spend a third model request.
    result = suggest_request_changes(data.original.model_copy(update={"use_model": False}))
    result["tool"] = explain_with_tool(result["suggestions"], data)
    return result


@app.post("/ask/repair/tools", openapi_extra={"requestBody": {
    "required": True, "content": {"application/json": {
        "schema": {"$ref": "#/components/schemas/RepairLookup"}}}}})
def select_tools(request: Request, data: RepairLookup = Depends(repair_body)):
    try:
        # model_copy preserves omitted query/body fields. Never run the older selector here.
        result = suggest_repairs(data.original.model_copy(update={"use_model": False}), None)
    except (ValueError, TypeError, ArithmeticError, RecursionError):
        raise HTTPException(422, "请核对报错、脱敏请求与接口定义。") from None
    return {**result, **explain_with_tools(result["suggestions"], data, started=request.state.tools_started)}


@app.post("/ask/repair/preview", response_model=PreviewResult, openapi_extra=preview_request_schema())
def preview_request(request: Request, data: PreviewInput = Depends(preview_body)):
    try:
        return preview_repairs(data, started=request.state.preview_started)
    except InvalidPreview:
        raise HTTPException(422, "请核对草稿、报错位置与本机接口定义。") from None


@app.post("/ask/repair/copy")
def make_request_copy(data: CopyInput):
    try:
        return build_copy(data)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/ask/check")
def check_request(data: CheckInput):
    try:
        return validate_sample(data.contract, data.request)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/ask/rag")
def ask_with_docs(data: RagQuestionInput):
    from error_hints import describe_errors, parse_validation_errors

    start = perf_counter()
    question = data.question.strip()
    if not question or len(question) > 100_000:
        raise HTTPException(status_code=422, detail="请输入 1 至 100000 个字符的问题或报错。")
    diagnostics = describe_errors(question)
    constraints, skipped = "", []
    try:
        if data.contract:
            operation, _, skipped = read_operation(data.contract)
            constraints = json.dumps(operation, ensure_ascii=False, separators=(",", ":"))
        ready = perf_counter()
        retrieved = retrieve_evidence(question, data.use_error_hints or data.local_only)
        found = perf_counter()
        if retrieved.route == "clarify":
            return {"answer": CLARIFICATION, "sources": [], "route": "clarify"}
        if not retrieved.items:
            return {"answer": "文档库中没有可供检索的内容。", "sources": []}
        if not data.use_error_hints and not data.local_only and not data.contract:
            # Preserve the original raw-vector API and V2.0 experiments.
            messages, sources = diagnosis_messages(question, diagnostics, retrieved.items)
            stats = None
        else:
            messages, sources, stats = prepare_context(
                question, diagnostics, retrieved.items, data.budget, constraints)
    except FileNotFoundError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    assembled = perf_counter()
    if data.local_only:
        summary = "\n".join(d["summary"] for d in diagnostics)
        result = {"answer": summary or ("已匹配相关资料，可展开查看原文。" if sources
                                      else "当前预算无法放入文档，请提高预算。")}
    else:
        result = complete_answer(messages)
    if stats is not None:
        timings = {"parse": ready-start, "retrieval": found-ready, "context": assembled-found,
                   "generation": 0 if data.local_only else perf_counter()-assembled}
        timings = {k:round(v*1000, 2) for k,v in timings.items()}
        result.update(context=stats, timing_ms=timings, route=retrieved.route, local_only=data.local_only,
                      degraded=retrieved.degraded)
        if data.contract:
            result.update(endpoint=operation["endpoint"], skipped=skipped)
        logger.info("rag route=%s local=%s context=%s ms=%s usage=%s",
                    retrieved.route, data.local_only, stats, timings, result.get("usage"))
    result["sources"] = sources
    if diagnostics:
        result["diagnostics"] = diagnostics
        if not parse_validation_errors(question, require_all=True):
            result["incomplete_diagnostics"] = True
    return result


def diagnosis_messages(question, diagnostics, matches: list[Evidence]):
    excerpts, sources = [], []
    for number, item in enumerate(matches, start=1):
        section = item.metadata.get("section")
        heading = f"{item.title} · {section}" if section else item.title
        excerpts.append(f"[{number}] {heading}\n{item.content}")
        source = {"number": number, "title": item.title, "source_url": item.source_url}
        if section:
            source["section"] = section
        sources.append(source)
    return build_messages(question, diagnostics, excerpts), sources


class WorkbenchFiles(StaticFiles):
    """Revalidate the entry page so an old bundle does not hide new controls."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if path in (".", "index.html"):
            response.headers["Cache-Control"] = "no-cache"
        return response


frontend_dir = os.getenv("FRONTEND_DIR")
if frontend_dir:
    app.mount("/", WorkbenchFiles(directory=frontend_dir, html=True), name="frontend")
