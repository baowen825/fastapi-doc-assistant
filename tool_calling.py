"""One user-approved, read-only lookup per diagnosis. No agent loop or request replay."""
import json
import os
from time import perf_counter

from openai import APITimeoutError, DefaultHttpxClient, OpenAI, OpenAIError
from pydantic import Field

from repair import LIMITS, RepairInput, StrictModel
from retrieval import RULE_TEXT

NAME = "read_field_constraints"
MODEL = "deepseek-flash"
TYPES = {"string", "integer", "number", "boolean", "array", "object", "null"}


class LookupConsent(StrictModel):
    confirm_cloud: bool = False


class RepairLookup(LookupConsent):
    original: RepairInput


class LookupArgs(StrictModel):
    error_index: int = Field(ge=1, le=20, description="当前报错列表中的原始序号，从 1 开始")


TOOL = {"type": "function", "function": {
    "name": NAME,
    "description": "只读查询当前接口中一个出错字段的约束和候选来源。只能选输入列出的序号。",
    "parameters": LookupArgs.model_json_schema(),
}}
SYSTEM = (
    "你是 FastAPI 422 排障助手。先调用一次 read_field_constraints 查询列表第一项的 error_index。"
    "收到工具结果后，用不超过 120 字的中文说明应改请求的哪个位置、接口约束和下一步。"
    "same_name_query 表示查询参数有同名候选，不能代替路径值，请用户确认是否采用。"
    "converted 表示本机有格式转换候选，需要用户确认。none 表示没有候选，需用户核对。"
    "不要猜测字段名、编号、原值、路径或具体业务值。只提供建议，禁止声称已修改或验证成功。"
)


def safe_limits(item):
    # No field names, free text, nested schemas, defaults, examples or enum values.
    if item["state"] == "hidden":
        return {}
    return {key: value for key, value in item["constraints"].items()
            if (key == "type" and isinstance(value, str) and value in TYPES)
            or (key in LIMITS and key != "type" and type(value) in (float, int)
                and abs(value) <= 10**15)}


def read_field_constraints(items, error_index):
    """Read a bound snapshot from read_operation or the plugin, never a model-provided URI."""
    item = items[error_index - 1]
    source = item["target"][0]
    candidate = "none"
    if item["action"] == "confirm_candidate":
        candidate = "same_name_query" if source == "path" else "converted"
    return {"error_index": error_index, "location": source,
            "constraints": safe_limits(item), "candidate_source": candidate}


def unique_object(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate argument")
    return dict(pairs)


def parse_call(choice, allowed):
    calls = choice.message.tool_calls
    # Reject the whole batch before executing anything, even if one call is valid.
    if choice.finish_reason != "tool_calls" or not calls or len(calls) != 1:
        raise ValueError("expected one tool request")
    call = calls[0]
    if (call.type != "function" or call.function.name != NAME or not isinstance(call.id, str)
            or not call.id.strip() or len(call.id) > 256 or not call.id.isprintable()):
        raise ValueError("unexpected tool or id")
    raw = call.function.arguments
    if not isinstance(raw, str) or len(raw) > 256:
        raise ValueError("invalid arguments")
    args = LookupArgs.model_validate(json.loads(raw, object_pairs_hook=unique_object))
    if args.error_index not in allowed:
        raise ValueError("out of scope")
    return call, args.error_index


def explain_with_tool(items, consent: LookupConsent, check_current=lambda: None):
    started = perf_counter()
    trace = {"model_requests": 0, "tool_calls": 0, "paired": False}

    def finish(status, **fields):
        return {**trace, "status": status, "elapsed_ms": round((perf_counter() - started) * 1000),
                **fields}

    if not consent.confirm_cloud:
        return finish("local", reason="未确认使用 DeepSeek。")
    errors = [{"error_index": i, "location": item["target"][0],
               "error_type": item["type"] if item["type"] in RULE_TEXT else "unknown"}
              for i, item in enumerate(items, 1) if safe_limits(item)]
    if not errors:
        return finish("local", reason="没有可查询的字段约束，请补充匹配的接口定义。")
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key or not key.strip():
        return finish("fallback", reason="未配置 DeepSeek 密钥。")

    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(errors)}]

    def turn(client, selection):
        trace["model_requests"] += 1
        result = client.chat.completions.create(
            model=MODEL, messages=messages, tools=[TOOL], tool_choice=selection,
            max_tokens=256, extra_body={"thinking": {"type": "disabled"}},
        )
        usage = result.usage
        if usage and type(usage.prompt_tokens) is int and type(usage.completion_tokens) is int:
            totals = trace.setdefault("usage", {"prompt_tokens": 0, "completion_tokens": 0})
            for name in totals:
                totals[name] += getattr(usage, name)
        if not result.choices or len(result.choices) != 1:
            raise ValueError("missing choice")
        return result.choices[0]

    try:
        with OpenAI(api_key=key, base_url="https://api.deepseek.com", timeout=30.0, max_retries=0,
                    http_client=DefaultHttpxClient(follow_redirects=False)) as client:
            choice = turn(client, {"type": "function", "function": {"name": NAME}})
            call, index = parse_call(choice, {e["error_index"] for e in errors})
            check_current()
            evidence = read_field_constraints(items, index)
            trace.update(tool_calls=1, name=NAME, **evidence)

            # Round-trip the same id without logging it or forwarding arbitrary assistant text.
            messages.extend([
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": call.id, "type": "function",
                     "function": {"name": NAME, "arguments": call.function.arguments}}]},
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps(evidence)},
            ])
            trace["paired"] = messages[-1]["tool_call_id"] == messages[-2]["tool_calls"][0]["id"]
            answer = turn(client, "none")
            check_current()
            text = answer.message.content
            if (answer.finish_reason != "stop" or answer.message.tool_calls
                    or not isinstance(text, str) or not text.strip() or len(text) > 800):
                raise ValueError("invalid final answer")
            return finish("completed", answer=text.strip())
    except APITimeoutError:
        return finish("fallback", reason="DeepSeek 响应超时，未重试。")
    except OpenAIError:
        return finish("fallback", reason="无法完成 DeepSeek 请求，请检查网络、密钥或余额。")
    except (ValueError, AttributeError, TypeError):
        reason = ("模型回复不完整或再次要求调用工具。" if trace["tool_calls"]
                  else "工具名称、数量、编号或参数未通过检查，未执行查询。")
        return finish("fallback", reason=reason)
