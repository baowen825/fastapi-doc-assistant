"""Opt-in, bounded read-only tool selection. No writes, retries or generated prose."""
import os
from contextvars import copy_context
from threading import BoundedSemaphore, Event, Thread
from time import monotonic

import httpx2
from fastapi import HTTPException
from openai import APITimeoutError, DefaultHttpxClient, OpenAI, OpenAIError

from context_budget import estimate
from tool_calling import MODEL
from tool_protocol import ProtocolError, definitions, encode, execute, parse_call, permissions, render_terminal

TOTAL_SECONDS, MODEL_SECONDS, TOOL_SECONDS = 20, 8, 2
MAX_REQUESTS, MAX_CALLS = 3, 2
BUDGET, OUTPUT = 3000, 256
_WORKER_SLOTS = BoundedSemaphore(8)

SYSTEM = (
    "你是只读排障选择器。调用工具时，每次回复的 tool_calls 必须包含恰好 1 个调用。"
    "禁止并行申请 2 个及以上调用，即使工具或序号不同。收到本次工具结果后再决定是否查下一项，最多两步，不重复。"
    "核实字段限制用 read_field_constraints，查规则或章节用 search_validation_evidence。"
    "body_required/query_required 分别表示请求体或查询参数的必填规则。候选来源不能证明业务值正确。"
    "终答只输出一个 JSON 对象，禁止正文和代码围栏。"
    '有证据时返回 {"route":"explain","steps":[1]}，steps 为已执行且非 empty 的工具步号，'
    "从 1 开始，可选一到两步，不重复。未查证的第 0 步不得输出 explain。"
    '追问时仅含 "route":"clarify"、"error_index"（原序号）和 "need"。'
    "缺约束时 need 用 contract，详情不全用 detail，需核实业务值用 business_value。"
)


class BudgetExceeded(Exception):
    pass


def _bounded(operation, deadline, limit, *, slots=None):
    """Bound waiting, not the OS thread. A timed-out worker cannot initiate another turn."""
    end = min(deadline, monotonic() + limit)
    if slots is None:
        slots = _WORKER_SLOTS
    cancelled, finished = Event(), Event()
    outcome = []

    def remaining():
        seconds = end - monotonic()
        if seconds <= 0 or cancelled.is_set():
            raise TimeoutError
        return seconds

    def worker():
        try:
            remaining()
            value = operation(remaining)
            if not cancelled.is_set():
                outcome.append((value, None))
        except Exception as exc:
            if not cancelled.is_set():
                outcome.append((None, exc))
        finally:
            slots.release()  # A caller timing out does not free a still-running worker.
            finished.set()

    remaining()
    if not slots.acquire(blocking=False):
        raise RuntimeError("worker capacity exhausted")
    try:
        # Carry the caller's log/privacy context into model and validation workers.
        Thread(target=copy_context().run, args=(worker,), daemon=True).start()
    except RuntimeError:
        slots.release()
        raise
    try:
        if not finished.wait(remaining()):
            raise TimeoutError
        remaining()
    except TimeoutError:
        cancelled.set()
        raise
    value, error = outcome[0]
    if error:
        raise error
    return value


def _request(api_key, payload, remaining, check_current, before_send=lambda: None):
    seconds = remaining()
    timeout = httpx2.Timeout(connect=min(seconds, 3), pool=min(seconds, 1),
                             write=min(seconds, 3), read=seconds)
    with OpenAI(api_key=api_key, base_url="https://api.deepseek.com", timeout=timeout,
                max_retries=0, http_client=DefaultHttpxClient(
                    timeout=timeout, follow_redirects=False)) as client:
        check_current()
        remaining()
        before_send()
        reply = client.chat.completions.create(model=MODEL, **payload, max_tokens=OUTPUT,
                                               extra_body={"thinking": {"type": "disabled"}})
        if not reply.choices or len(reply.choices) != 1:
            raise ProtocolError("protocol_shape")
        return reply.choices[0]


def _payload(messages, available, count):
    selectable = available if count < MAX_CALLS else set()
    payload = {"messages": messages, "tool_choice": "auto" if selectable else "none"}
    if selectable:
        payload["tools"] = definitions(selectable)
    if estimate(encode(payload)) + 4 * len(messages) + OUTPUT > BUDGET:
        raise BudgetExceeded
    return payload


def _pair(messages, call, result, available, count):
    """Trim optional facts only before appending. Never mutate transmitted history."""
    while True:
        pair = [{"role": "assistant", "content": None, "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call["id"], "content": encode(result)}]
        try:
            _payload(messages + pair, available, count)
            return messages + pair, result
        except BudgetExceeded:
            rows = result.get("items", [])
            required = [row for row in rows if row["kind"] == "error_rule"]
            if not required or len(required) == len(rows):
                raise
            result = {**result, "items": [{**row, "ref": n} for n, row in enumerate(required, 1)]}


def explain_with_tools(items, consent, check_current=lambda: None, *, started=None, reserve_request=None):
    started = monotonic() if started is None else started
    deadline = started + TOTAL_SECONDS
    trace = {"model_requests": 0, "tool_calls": 0, "steps": []}

    def finish(status, route="local", answer="", reason=None):
        details = {**trace, "status": status, "elapsed_ms": round((monotonic() - started) * 1000)}
        if reason:
            details["reason"] = reason
        return {"route": route, "answer": answer, "tool": details}

    errors, available, needs, question = permissions(items)
    if not available or not consent.confirm_cloud:
        if question and not available:
            return finish("local", "clarify", question)
        return finish("local", answer="已保留本地建议。")
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        return finish("fallback", reason="missing_key")

    seen_ids, results = set(), []
    # allowed_needs may reveal input availability. Keep that policy local.
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": encode(errors)}]
    try:
        while trace["model_requests"] < MAX_REQUESTS:
            payload = _payload(messages, available, len(results))
            if monotonic() >= deadline:
                raise TimeoutError
            def request_model(left):
                def before_send():
                    number = trace["model_requests"] + 1
                    if reserve_request is not None:
                        reserve_request(number)
                        check_current()
                        left()
                    trace["model_requests"] = number
                return _request(key, payload, left, check_current, before_send)

            choice = _bounded(request_model, deadline, MODEL_SECONDS)
            check_current()
            if monotonic() >= deadline:
                raise TimeoutError
            if choice.finish_reason == "stop":
                route, answer = render_terminal(choice, items, results, needs)
                if monotonic() >= deadline:
                    raise TimeoutError
                return finish("completed", route, answer)
            if payload["tool_choice"] == "none":
                raise ProtocolError("protocol_terminal")
            selection, call = parse_call(choice, available, seen_ids)
            seen_ids.add(call["id"])
            available.remove(selection)
            def run_tool(_):
                trace["tool_calls"] += 1
                return execute(items, selection)

            result = _bounded(run_tool, deadline, TOOL_SECONDS)
            check_current()
            messages, result = _pair(messages, call, result, available, trace["tool_calls"])
            results.append(result)
            trace["steps"].append({"n": len(results), "name": selection[0],
                                   "error_index": selection[1], "status": result.get("status", "ok"),
                                   "paired": messages[-1]["tool_call_id"] == call["id"]})
        return finish("fallback", reason="limit")
    except HTTPException as exc:
        if exc.status_code in (403, 404):
            raise
        return finish("fallback", reason="unavailable")
    except (TimeoutError, APITimeoutError, httpx2.TimeoutException):
        return finish("fallback", reason="timeout")
    except BudgetExceeded:
        return finish("fallback", reason="budget")
    except (OpenAIError, httpx2.HTTPError):
        return finish("fallback", reason="service")
    except (ValueError, TypeError, AttributeError, RecursionError, OverflowError) as exc:
        trace["detail_code"] = exc.code if isinstance(exc, ProtocolError) else "protocol_shape"
        return finish("fallback", reason="protocol")
    except Exception:
        # Fail closed even for an unexpected implementation/driver error. Never echo it.
        return finish("fallback", reason="unavailable")
