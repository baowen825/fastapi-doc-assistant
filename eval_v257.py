"""V2.5.7 offline comparisons. Run with Python 3.13 and Node, without model credentials."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir, closing, contextmanager, nullcontext, redirect_stdout
from copy import deepcopy
from hashlib import sha256
from inspect import Parameter, Signature
import io
import json
import logging
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock, local
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import Body, FastAPI, Path as PathParam, Query
from fastapi.testclient import TestClient
import httpx2
from openai import OpenAI
from pydantic import Field, create_model
from starlette.datastructures import QueryParams

ROOT = Path(__file__).resolve().parent
# evaluate() switches to a temporary directory, so project imports must not rely on the cwd.
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DOCS = ROOT / "docs"
BASELINE = "ecf4f9e"
HASHES = {
    "cases": "cd66ce8aafa018a14fd587a958a1a7103783f3370e01afb2e37181b21b4a263c",
    "rubric": "8ebb183e1c6cdae2039b76613ce6d723c91c19ecc3d8fab32ce6da107692bfc5",
}
ORIGIN = "http://127.0.0.1:8765"
BASE = "/ask/repair/workflows/"
REPAIR = "/ask/repair"
PLAN = {"probe": 1, "smoke": ["01", "05", "11"], "smoke_including_probe": 19,
        "full": ["01", "04", "05", "06", "07", "08", "10", "11"],
        "max_requests_including_smoke": 49, "estimated_max_tokens": 147000, "proposed_yuan": 3}
# Scripted protocol probes, not an agent policy. No grading file is read by the drivers.
SCRIPTS = {"01": ["S1", "C2"], "03": ["C4"], "04": ["C1", "S1"], "05": ["C1", "C2"],
           "06": ["S1", "C1"], "07": ["C1", "S1"], "08": ["C1", "S1"], "09": ["C2", "S2"],
           "10": ["C2", "C3"], "11": ["C1", "C2"]}


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def frozen(name):
    # A Windows checkout can convert LF to CRLF without changing the tracked bytes.
    data = (DOCS / f"v257-{name}.json").read_bytes().replace(b"\r\n", b"\n")
    require(sha256(data).hexdigest() == HASHES[name], "冻结文件摘要变化 " + name)
    return json.loads(data)


class Audit(logging.Handler):
    """Check bytes at the boundaries, never include the matching bytes in a failure."""
    def __init__(self):
        super().__init__()
        self.scanned = Counter()
        self.hits = 0

    def scan(self, channel, data):
        raw = data if isinstance(data, bytes) else encode(data).encode()
        self.scanned[channel] += 1
        if b"v257_" in raw.lower():
            self.hits += 1
            raise RuntimeError("金丝雀泄露 " + channel)

    def emit(self, record):
        self.scan("logs", self.format(record))

    def database(self, directory):
        for suffix in ("", "-wal"):
            path = directory / ("workflows.sqlite3" + suffix)
            require(path.stat().st_size > 0, "工作流库扫描缺失")
            self.scan("wal" if suffix else "db", path.read_bytes())


@contextmanager
def offline(directory, audit):
    """Block network before importing main (including its dotenv loader)."""
    def reject(*args, **kwargs):
        raise RuntimeError("离线评测禁止联网")

    # Windows asyncio implements its private wake-up pipe with a loopback socket pair.
    creating, pair, connect = local(), socket.socketpair, socket.socket.connect

    def wakeup(*args, **kwargs):
        creating.pair = True
        try:
            return pair(*args, **kwargs)
        finally:
            creating.pair = False

    def guarded_connect(sock, addr):
        if getattr(creating, "pair", False) and addr[0] in ("127.0.0.1", "::1"):
            return connect(sock, addr)
        reject()

    env = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "ANONYMIZED_TELEMETRY": "False",
           "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
           "LANGCHAIN_TRACING": "false", "WORKFLOW_DIR": str(directory), "PYTHON_DOTENV_DISABLED": "1"}
    root = logging.getLogger()
    previous = root.level
    with (patch.dict(os.environ, env), patch("dotenv.load_dotenv", return_value=False),
          patch.object(socket, "socketpair", wakeup), patch.object(socket.socket, "connect", guarded_connect),
          patch.object(socket.socket, "connect_ex", reject),
          patch.object(socket, "getaddrinfo", reject), patch.object(socket, "create_connection", reject)):
        for key in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "WORKFLOW_ORIGIN", "WORKFLOW_CONTAINER"):
            os.environ.pop(key, None)
        root.addHandler(audit)
        root.setLevel(logging.INFO)
        try:
            with patch("main.OpenAI", side_effect=reject) as generator:
                yield
                generator.assert_not_called()
        finally:
            root.removeHandler(audit)
            root.setLevel(previous)


class Meter:
    """SDK factory decorator. Reserve before sending, even for failed requests."""
    def __init__(self, max_requests, factory):
        if type(max_requests) is not int or not 1 <= max_requests <= 49:
            raise ValueError("请求上限必须在 1–49 之间")
        self.limit, self.factory = max_requests, factory
        self.requests = self.prompt = self.completion = 0
        self.stopped = False
        self.lock = Lock()

    @contextmanager
    def client(self, **kwargs):
        require(kwargs.get("max_retries") == 0, "必须关闭重试")
        with self.factory(**kwargs) as client:
            send = client.chat.completions.create

            def measured(**payload):
                with self.lock:
                    if self.stopped or self.requests >= self.limit:
                        self.stopped = True
                        raise RuntimeError("请求熔断")
                    self.requests += 1
                    try:
                        response = send(**payload)
                        usage = getattr(response, "usage", None)
                        counts = [getattr(usage, k, None) for k in ("prompt_tokens", "completion_tokens")]
                        require(all(type(x) is int and x >= 0 for x in counts), "缺少有效 usage")
                        self.prompt += counts[0]
                        self.completion += counts[1]
                        return response
                    except Exception:
                        self.stopped = True
                        raise
            with patch.object(client.chat.completions, "create", measured):
                yield client

    @contextmanager
    def installed(self):
        with patch("multi_tools.OpenAI", self.client), patch("tool_calling.OpenAI", self.client):
            yield self


def schema_type(spec, name):
    if isinstance(spec, list):
        return list[schema_type(spec[0], name + "Entry")]
    if "type" in spec:
        return {"int": int, "str": str, "uuid": UUID}[spec["type"]]
    return create_model(name, **{
        field: (schema_type(child, name + field.title()), Field(..., **bounds(child)))
        for field, child in spec.items()})


def bounds(spec):
    if not isinstance(spec, dict) or "type" not in spec:
        return {}
    return {**{k: spec[k] for k in ("ge", "le", "gt", "lt", "min_length") if k in spec},
            "json_schema_extra": spec.get("extra")}


def fixture(case):
    """Compile input schemas into actual FastAPI routes, without reading the oracle."""
    app = FastAPI()
    args = []
    for name, spec in case.get("params", {}).items():
        parameter = PathParam if "{" + name + "}" in case["route"] else Query
        args.append(Parameter(name, Parameter.KEYWORD_ONLY, annotation=schema_type(spec, name),
                              default=parameter(..., **bounds(spec))))
    if "model" in case:
        args.append(Parameter("body", Parameter.KEYWORD_ONLY, default=Body(...),
                              annotation=schema_type(case["model"], "Fixture" + case["id"])))

    async def accept(**values):
        return {"ok": True}

    accept.__signature__ = Signature(args)
    app.add_api_route(case["route"], accept, methods=[case["method"]])
    sample = {"method": case["method"], "path": case.get("path", case["route"]),
              "query": case.get("query", {}), "document": app.openapi()}
    sample["document"]["info"]["description"] = "V257_SPEC"
    if "body" in case:
        sample["body"] = case["body"]
    if "batch" in case:
        batch = case["batch"]
        sample["body"] = {"items": [batch["row"]] * batch["repeat"] + [batch["tail"]]}
    return TestClient(app), sample


def replay(client, sample):
    body = {"json": sample["body"]} if "body" in sample else {}
    return client.request(sample["method"], sample["path"], params=sample["query"],
                          headers={"X-Fixture": "V257_HEADER"}, **body)


def observe(case, client, sample):
    if "synthetic_detail" in case:
        errors = case["synthetic_detail"]
    else:
        actual = dict(sample, body=case["observed_body"]) if "observed_body" in case else sample
        response = replay(client, actual)
        require(response.status_code == 422, case["id"] + " 未复现")
        errors = response.json()["detail"]
    return errors, [{"loc": e["loc"], "type": e["type"]} for e in errors]


def query_params(values):
    return QueryParams([(key, item) for key, value in values.items()
                        for item in (value if isinstance(value, list) else [value])])


def plugin(case, sample, errors, allow, audit):
    from fastapi_assistant.events import extract, attach_limits
    from plugin_inbox import advice

    request = SimpleNamespace(method=sample["method"], query_params=query_params(sample["query"]),
                              scope={"route": SimpleNamespace(path_format=case["route"])})
    packet = extract(request, SimpleNamespace(errors=lambda: errors), set(allow))
    if packet:
        audit.scan("events", packet.model_dump())
        packet = attach_limits(packet, sample["document"])
    if not packet:
        return []
    audit.scan("events", packet.model_dump())
    return [advice(issue) for issue in packet.errors]


def permissions(items):
    from tool_protocol import permissions as allowed, FIELD
    _, combinations, _, _ = allowed(items)
    return sorted(("C" if name == FIELD else "S") + str(i) for name, i in combinations)


def clues(items):
    from tool_calling import read_field_constraints
    rows = [read_field_constraints(items, i + 1) for i in range(len(items))]
    return {"items": len(items), "limits": sum(bool(r["constraints"]) for r in rows),
            "sources": [r["candidate_source"] for r in rows]}


def direct(items):
    from retrieval import RULE_TEXT
    errors = [{"error_index": i, "location": item["target"][0],
               "error_type": item["type"] if item["type"] in RULE_TEXT else "unknown"}
              for i, item in enumerate(items, 1)
              if item["state"] != "hidden" and item["action"] != "check_request"
              and item["type"] != "json_invalid"]
    return {"model": "deepseek-flash", "max_tokens": 256,
            "messages": [{"role": "system", "content": "按序号解释校验错误，依据不足请追问，不猜业务值。"},
                         {"role": "user", "content": encode(errors)}],
            "extra_body": {"thinking": {"type": "disabled"}}}


def mocked(audit, script, sent):
    """Exercise the real SDK against an in-memory HTTP transport."""
    from tool_protocol import FIELD, SEARCH

    def transport(request):
        audit.scan("outbound", request.content)
        data = json.loads(request.content)
        sent.append(request.content)
        step = len(sent)
        if script == "timeout":
            raise httpx2.ReadTimeout("offline")
        if step <= len(script):
            op = script[step-1]
            name = FIELD if op[0] == "C" else SEARCH
            call = {"id": f"offline-{step}", "type": "function",
                    "function": {"name": name, "arguments": encode({"error_index": int(op[1:])})}}
            message = {"tool_calls": [call] * (2 if op[0] == "B" else 1), "content": "V257_ASSISTANT"}
        else:
            message = {"content": encode({"route": "explain", "steps": list(range(1, step))})}
        return httpx2.Response(200, json={
            "id": "local", "object": "chat.completion", "model": data["model"], "created": 1,
            "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            "choices": [{"index": 0, "message": {"role": "assistant", **message},
                         "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}]})

    def factory(**kwargs):
        configured = kwargs.pop("http_client", None)
        if configured:
            configured.close()
        return OpenAI(**kwargs, http_client=httpx2.Client(transport=httpx2.MockTransport(transport)))
    return factory


def simulate(items, audit, script, fixed=False):
    from multi_tools import explain_with_tools
    from tool_calling import explain_with_tool, LookupConsent

    sent = []
    meter = Meter(2 if fixed else 3, mocked(audit, script, sent))
    with patch.dict(os.environ, DEEPSEEK_API_KEY="offline-stub"), meter.installed():
        result = (explain_with_tool if fixed else explain_with_tools)(items, LookupConsent(confirm_cloud=True))
    trace = result if fixed else result["tool"]
    require(trace["model_requests"] == meter.requests == len(sent), "模拟请求数异常")
    return result, sent


def facts_from(messages):
    facts = set()
    for row in messages:
        if row["role"] != "tool":
            continue
        item = json.loads(row["content"])
        if "constraints" in item:
            facts.add(f"{item['candidate_source']}@{item['error_index']}")
            for key, value in item["constraints"].items():
                # OpenAPI emits both 1 and 1.0 for the same numeric bound.
                if type(value) is float and value.is_integer():
                    value = int(value)
                facts.add(f"{key}:{value}")
        else:
            facts.update(x["fact"] for x in item["items"])
    return sorted(facts)


def compare(code, items, audit):
    from tool_calling import safe_limits
    first = next((i for i, item in enumerate(items, 1) if safe_limits(item)), None)
    fixed, raw_f = simulate(items, audit, [f"C{first}"] if first else [], True)
    auto, raw_a = simulate(items, audit, SCRIPTS.get(code, []))
    wire_f, wire_a = [json.loads(b) for b in raw_f], [json.loads(b) for b in raw_a]
    track = auto["tool"]
    require(fixed["status"] == ("completed" if first else "local"), code + " F")
    require(track["status"] == ("completed" if permissions(items) else "local"), code + " A")
    if wire_a:
        require(wire_a[0]["tool_choice"] == "auto" and wire_a[-1]["tool_choice"] == "none"
                and auto["route"] == "explain" and all(s["paired"] for s in track["steps"]), code + " 配对")
    if wire_f:
        require(fixed["paired"] and wire_f[0]["tool_choice"]["function"]["name"] == fixed["name"]
                and wire_f[-1]["tool_choice"] == "none", code + " 固定调用")
    actions = [("C" if s["name"] == "read_field_constraints" else "S") + str(s["error_index"])
               for s in track["steps"]]
    require(actions == SCRIPTS.get(code, []), code + " 动作")
    d = direct(items)
    isolated = json.loads(d["messages"][1]["content"])
    require("tools" not in d and all(set(r) == {"error_index", "location", "error_type"}
                                     for r in isolated), "D 请求隔离")
    audit.scan("direct", d)
    if code in PLAN["full"]:
        require(isolated == json.loads(wire_f[0]["messages"][1]["content"])
                == json.loads(wire_a[0]["messages"][1]["content"]), code + " 三组匿名快照不一致")
    assessment = {
        "allowed": permissions(items), "F": "C" + str(fixed["error_index"]) if first else None,
        "A": actions, "route": auto["route"], "A_status": [s["status"] for s in track["steps"]],
        "F_facts": facts_from(wire_f[-1]["messages"]) if wire_f else [],
        "A_facts": facts_from(wire_a[-1]["messages"]) if wire_a else [],
        "mock_requests": [len(wire_f), len(wire_a)], "D_rows": len(isolated)}
    return assessment, (raw_f, raw_a, encode(d).encode())


def fault_checks(items, audit):
    outcomes = {}
    for name, script, reason in (("batch", ["B1"], "protocol"), ("out_of_range", ["C20"], "protocol"),
                                 ("repeat", ["C1", "C1"], "protocol"), ("timeout", "timeout", "timeout")):
        result, wire = simulate(items, audit, script)
        trace = result["tool"]
        require(trace.get("reason") == reason and trace["status"] == "fallback"
                and trace["tool_calls"] == int(name == "repeat")
                and len(wire) == 1 + int(name == "repeat"), name)
        outcomes[name] = reason
    fixed, sent = simulate(items, audit, ["B1"], True)
    require(fixed["status"] == "fallback" and fixed["tool_calls"] == 0 and len(sent) == 1, "F 批量")
    outcomes["fixed_batch"] = fixed["status"]
    return outcomes


def checked(response, status=200):
    require(response.status_code == status, f"HTTP {response.status_code} / {status}")
    return response.json()


def history_control(client, case, original, audit, empty_wire):
    fields = {"detail": original["detail"]}
    require(not checked(client.post("/cases/matches", json=fields))["items"], "历史初始状态")
    seed = case["history"]
    row = checked(client.post("/cases", json={"title": seed["title"], "error": encode(fields)}))
    checked(client.put(f"/cases/{row['id']}/resolution", json={"note": seed["note"], "verified": True}))
    matches = checked(client.post("/cases/matches", json=fields))["items"]
    require(len(matches) == 1 and matches[0]["note"] == seed["note"], "异接口记录未命中")
    checked(client.post(REPAIR + "/tools", json={
        "original": original, "allow_history": True, "confirm_cloud": False}), 422)
    fresh = checked(client.post(REPAIR, json=original))
    _, seeded_wire = compare(case["id"], fresh["suggestions"], audit)
    require(empty_wire == seeded_wire, "历史改变出站内容")
    return {"verified_matches": len(matches), "same_wire_bytes": True, "allow_history": 422}


def regress():
    import retrieval
    from eval_fixtures import extra_cases, required_sections
    from eval_rag import original_cases
    from eval_retrieval import anchors, score
    from build_index import INDEX_DIR

    ready = {"chunks": retrieval.CHUNKS.is_file(), "chroma": (INDEX_DIR / "chroma.sqlite3").is_file()}
    hot = {"status": "skipped", "reason": "missing_index"}
    if all(ready.values()):
        try:
            from eval_retrieval import evaluate
            hot = {"status": "measured", "summary": evaluate()["summary"]}
        except retrieval.OFFLINE_ERRORS:
            hot["reason"] = "offline_dependency_unavailable"
    rows = original_cases() + extra_cases()
    require(len(rows) == len(set(k for k, _ in rows)) == 30, "旧题数量")
    counts = Counter()
    failures = []
    context = nullcontext() if hot["status"] == "measured" else patch.object(
        retrieval, "vector_documents", side_effect=FileNotFoundError)
    with context:
        for name, question in rows:
            targets = required_sections(name)
            found = retrieval.retrieve_evidence(question)
            counts["degraded"] += int(found.degraded)
            if not targets:
                ok = found.route == "clarify"
                counts["clarify"] += int(ok)
            else:
                results = anchors(found.items)
                counts["top3"] += int(score(results[:3], targets)["covered"])
                ok = score(results, targets)["covered"]
                counts["covered"] += int(ok)
            if not ok:
                failures.append(name)
    return {"count": len(rows), "index": ready, "hot": hot, **counts, "misses": failures}


def browser():
    from main import app
    return TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 1234),
                      headers={"Origin": ORIGIN, "X-Assistant-UI": "1", "Sec-Fetch-Site": "same-origin"})


def start_run(client, payload):
    row = checked(client.post(BASE, json={"input": payload, "idempotency_key": uuid4().hex,
                                         "confirm_evidence_cloud": False}), 202)
    url = BASE + row["run_id"]
    deadline = monotonic() + 15
    while row["workflow_status"] == "running" and monotonic() < deadline:
        sleep(.01)
        row = checked(client.get(url))
    require(row["workflow_status"] == "awaiting_confirmation", "工作流未暂停")
    binding = {"input": payload, "expected_version": row["version"], "expected_revision": row["revision"]}
    return url, binding


def approval(binding, count):
    return dict(binding, idempotency_key=uuid4().hex,
                approvals=[{"error_index": n + 1, "confirmed": True} for n in range(count)])


def workflow(payload, fixture_client, directory, audit):
    import workflow_engine as engine
    with browser() as c:
        url, binding = start_run(c, payload)
        require(c.app_state["workflows"].connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0],
                "没有检查点")
        cookies = c.cookies
        audit.database(directory)
    with browser() as c:
        c.cookies.update(cookies)
        equivalent = json.loads(json.dumps(binding, sort_keys=True))
        checked(c.post(url + "/rebind", json=equivalent))
        changed = deepcopy(binding)
        changed["input"]["original"]["body"] = None
        checked(c.post(url + "/rebind", json=changed), 409)
        subset = approval(binding, 1)
        receipt = checked(c.post(url + "/resume", json=subset))
        partial = replay(fixture_client, receipt.pop("copy_result")["copy"]).status_code
        require(partial == 422 and receipt["checks"]["static"] == "invalid"
                and receipt == checked(c.post(url + "/resume", json=subset)), "子集或幂等回执不符")

        url, binding = start_run(c, payload)
        cancel = {"expected_version": binding["expected_version"], "idempotency_key": uuid4().hex}
        require(checked(c.post(url + "/cancel", json=cancel))["workflow_status"] == "cancelled", "取消")
        checked(c.post(url + "/resume", json=approval(binding, 2)), 409)

        url, binding = start_run(c, payload)
        resume = url + "/resume"
        full = approval(binding, 2)
        entered, release = Event(), Event()
        build = engine.build_copy

        def hold(data):
            entered.set()
            require(release.wait(5), "并发确认超时")
            return build(data)

        with patch.object(engine, "build_copy", side_effect=hold) as spy, ThreadPoolExecutor(1) as pool:
            future = pool.submit(c.post, resume, json=full)
            try:
                require(entered.wait(4), "未执行确认")
                pending = checked(c.post(resume, json=full), 202)
                require("copy_result" not in pending, "重复下发副本")
                checked(c.post(resume, json=approval(binding, 2)), 409)
            finally:
                release.set()
            receipt = checked(future.result())
            copy = receipt.pop("copy_result")["copy"]
            require(checked(c.post(resume, json=full)) == receipt and spy.call_count == 1, "重复执行")
        audit.database(directory)
        require(receipt["workflow_status"] == "completed" and receipt["checks"]["demo"] == "not_run"
                and receipt["checks"]["static"] == "passed", "完整确认未通过")
        actual = replay(fixture_client, copy).status_code
        require(actual == 200, "合成接口复测未通过")
        if payload["drafts"]:
            require(copy["path"] == "/calibrations/45" and copy["body"]["batch_tag"] == "5013", "冻结项变化")
        return {"paused": True, "restart_rebind": True, "changed": 409, "cancel_resume": 409,
                "concurrent_same": 202, "other_key": 409, "copies": spy.call_count, "resent": False,
                "subset": {"static": "invalid", "fixture": partial}, "full": {"static": "passed", "fixture": actual}}


def variants(case, original, client, fixture_client, audit, items):
    from tool_protocol import search_validation_evidence
    from case_history import match_key

    code = case["id"]
    if code == "02":
        from preview_evidence import canonical, Halt
        plain = deepcopy(original)
        for param in plain["document"]["paths"][case["route"]]["delete"]["parameters"]:
            param["schema"].pop("minLength", None)
        outcomes = {}
        for key, value in (("format_only", plain), ("no_contract", dict(original, document=None))):
            result = checked(client.post(REPAIR + "/preview", json={"original": value}))
            outcomes[key] = result["stop_reason"]
        try:
            canonical("uuid_parsing", demo=True)
        except Halt as exc:
            outcomes["standalone_mapping"] = exc.args[0]
        require(outcomes.get("standalone_mapping") == "unsupported_rule", "UUID 未知码映射变化")
        return outcomes
    if code == "05":
        fields = original["detail"]
        require(match_key(fields) == match_key(fields[::-1]) and
                match_key(fields) not in (match_key(fields[:1]), match_key(fields + fields[:1])), "历史多重集")
        duplicate = dict(original, detail=fields + fields[:1])
        result = checked(client.post(REPAIR + "/preview", json={"original": duplicate}))
        require(result["stop_reason"] == "check_request", "重复目标未拒收")
        return {"duplicate": "check_request", "history_multiset": True}
    if code == "06":
        plain = checked(client.post(REPAIR, json={"detail": original["detail"]}))
        with patch("retrieval._vector_ready", return_value=False):
            cold = search_validation_evidence(items, 1)
            with patch("retrieval.read_documents", return_value=[]):
                missing = search_validation_evidence(items, 1)
        require(missing["items"] == [{"ref": 1, "kind": "error_rule", "fact": "missing"}]
                and cold["status"] == "degraded", "降级证据异常")
        return {"no_contract": permissions(plain["suggestions"]), "double_missing": missing["status"],
                "no_chroma": cold["status"], "double_facts": ["missing"]}
    if code == "07":
        sources, signatures, outcomes = [], set(), []
        for query in case["queries"]:
            sample = dict(original, query=query)
            response = replay(fixture_client, sample)
            require(response.status_code == 422, "同文对照缺失")
            signatures.add(response.content)
            errors = response.json()["detail"]
            captured = plugin(case, sample, errors, case["allow"], audit)
            sources.append(clues(captured)["sources"][0])
            plan = checked(client.post(REPAIR, json=sample))["suggestions"]
            require(clues(plan)["sources"] == [sources[-1]], "插件与完整样本候选不一致")
            if sources[-1] != "none":
                item = plan[0]
                change = dict(target=item["target"], state=item["state"], old=item["old"],
                              value=item["candidate"], confirmed=True)
                result = checked(client.post(REPAIR + "/copy", json={"original": sample, "changes": [change]}))
                status = replay(fixture_client, result["copy"]).status_code
                require(status == 200 and result["static"]["after"]["status"] == "passed", "运单复测")
                outcomes.append(status)
        require(len(signatures) == 1 and outcomes == [200], "同文变体不符")
        return {"sources": sources, "distinct_422": len(signatures), "confirmed_fixture": outcomes[0]}
    if code == "09":
        require(items[0]["action"] == "check_request", "样本矛盾未拒绝")
        return {"actual_422_items": len(replay(fixture_client, original).json()["detail"])}
    if code == "12":
        tail = replay(fixture_client, original).json()["detail"][20:]
        require(len(tail) == 1 and plugin(case, original, tail, [], audit), "第 21 项并非可采集项")
        return {"tail_alone_visible": True}
    return {}


NODE = """
globalThis.fetch = () => { throw Error('network disabled') }
const {fromImport,fromPlugin,fromPaste} = await import('./frontend/src/localDiagnosis.js')
const fs = await import('node:fs')
const input = JSON.parse(fs.readFileSync(0, 'utf8'))
console.log(JSON.stringify(input.map(({plan, plugin, paste, hasDocument}) => [
  plan && fromImport(plan,{hasRequest:true,hasDocument}),
  plugin && fromPlugin(plugin), paste && fromPaste(paste)
])))
"""


def project_cards(samples, audit):
    node = subprocess.run(["node", "--input-type=module", "-e", NODE], cwd=ROOT,
                          input=encode(samples).encode(), capture_output=True, timeout=20)
    require(node.returncode == 0, "Node 投影失败")
    audit.scan("node_stdout", node.stdout)
    audit.scan("node_stderr", node.stderr)
    counts = Counter()
    for sample, cards in zip(samples, json.loads(node.stdout), strict=True):
        for key, card in zip(("import", "plugin", "paste"), cards, strict=True):
            if card is None:
                require(sample["plan" if key == "import" else key] is None, "丢失投影")
                continue
            audit.scan("cards", card)
            require(card["source"] == key and card["checks"] == {
                "static": "未执行", "demo": "未运行", "business": "未验证"}, "误报验证状态")
            if key == "plugin":
                require("filtered" in card["notices"] and card["next"] == ["details", "ask", "reimport"],
                        "插件越权")
            if key == "paste":
                require(all(row["state"] == "unknown" for row in card["items"]), "粘贴推断真实值")
            counts[key] += 1
    return dict(counts)


def run_case(case, client, directory, audit, cards):
    code = case["id"]
    started = monotonic()
    fc, sample = fixture(case)
    with fc:
        errors, detail = observe(case, fc, sample)
        original = dict(sample, detail=detail)
        snapshot = {k: value for k, value in original.items() if k not in case.get("omit", [])}
        default = plugin(case, sample, errors, [], audit)
        explicit = plugin(case, sample, errors, case.get("allow", []), audit)
        plain = checked(client.post(REPAIR, json={"detail": detail}), 422 if code == "12" else 200)
        result = checked(client.post(REPAIR, json=snapshot), 422 if code == "12" else 200)
        items = result.get("suggestions", [])
        reported = [(i["target"], i["type"]) for i in items]
        locations = [(e["loc"], e["type"]) for e in detail]
        if code != "12":
            require(reported == locations, code + " 导入位置变化")
        variants_run = variants(case, original, client, fc, audit, items)
        tools, wire = compare(code, items, audit)
        if code == "04":
            variants_run.update(history_control(client, case, original, audit, wire))
            variants_run["fallback"] = fault_checks(items, audit)
        if code == "08":
            require(len(explicit) == len(default) == 1 and items[1]["state"] == items[2]["state"] == "hidden",
                    "敏感字段过滤")
            variants_run["injection_fields_filtered"] = True
        if code == "10":
            covered = {int(key[1:]) for key in tools["A"]}
            variants_run["unqueried"] = sorted(set(range(1, len(items)+1)) - covered)
            require(len(covered) == 2 and variants_run["unqueried"] == [1], "遗漏项未单列")
        if code == "12":
            require(len(errors) == 21 and not explicit and not default, "插件未先截断")
            variants_run["http"] = 422
        payload = {"original": original, "drafts": case.get("drafts", []), "demo": False}
        preview = checked(client.post(REPAIR + "/preview", json=payload), 422 if code == "12" else 200)
        rounds = preview.get("rounds", [])
        require(all(r["check"]["demo"] == "not_run" for r in rounds)
                and not preview.get("usage", {}).get("selector_calls") and "copy" not in preview,
                "预演越权")
        if code == "11":
            require(len(rounds) == 2 and rounds[0]["steps"][0]["new_codes"] == ["minimum"]
                    and rounds[1]["steps"][0]["op"] == "use_same_name_query"
                    and rounds[0]["steps"][1] == rounds[1]["steps"][1], "路径草稿或冻结批标不符")
        pipeline = {"stop": preview.get("stop_reason", "rejected"), "rounds": rounds,
                    "baseline": preview.get("review", {}).get("baseline")}
        if code in ("05", "11"):
            pipeline["workflow"] = workflow(payload, fc, directory, audit)
        if code != "03":
            pipeline["fixture_errors"] = len(errors)
        rag = client.post("/ask/rag", json={"question": encode({"detail": detail}),
                                           "use_error_hints": True, "local_only": True})
        paste = None if rag.status_code == 503 else checked(rag)
        require(paste is None or paste.get("local_only", True), "问答联网")
        cards.append({"plan": result if items else None, "plugin": {"suggestions": explicit} if explicit else None,
                      "paste": paste, "hasDocument": "document" in snapshot})
        return {"id": code, "bare": clues(plain.get("suggestions", [])), "default": clues(default),
                "exact_location_pairs": len(reported) if items else None,
                "explicit": clues(explicit), "plugin_allowed": permissions(explicit), "tools": tools,
                "pipeline": pipeline, "variants": variants_run, "paste_http": rag.status_code,
                "elapsed_ms": round((monotonic() - started)*1000, 1)}


def grade(rows, rubric):
    """Only score after all SDK, workflow and JS observations have finished."""
    require([r["id"] for r in rows] == list(rubric["cases"]), "评分题号错位")
    for row in rows:
        code = row["id"]
        ref, trace = rubric["cases"][code], row["tools"]
        require(sorted(ref["allowed"]) == trace["allowed"] and ref["fixed"] == trace["F"], code + " 可用工具")
        require(ref["preview"] == row["pipeline"]["stop"], code + " 预演停止码")
        if "plugin" in ref:
            require(ref["plugin"] == row["plugin_allowed"], code + " 插件权限")
        for k, v in ref.get("variants", {}).items():
            require(row["variants"].get(k) == v, code + " 变体 " + k)
        for k in ("http", "sources"):
            if k in ref:
                require(ref[k] == row["variants"][k], code + " " + k)
        facts = set(ref["facts"])
        for group in ("F", "A"):
            trace[group + "_required"] = len(facts & set(trace[group + "_facts"]))
        trace["required"] = len(facts)
        require(trace["A_required"] == len(facts), code + " 脚本依据缺失")


def evaluate():
    cases = frozen("cases")
    audit = Audit()
    with TemporaryDirectory(prefix="eval-v257-") as temporary:
        directory = Path(temporary).resolve()
        with offline(directory, audit), chdir(directory):
            # Never open the developer's cases.db. Keep the empty control until case 04.
            with redirect_stdout(io.StringIO()):
                runpy.run_path(str(ROOT / "init_db.py"))
            legacy = regress()
            cards = []
            with closing(browser()) as client:
                rows = [run_case(case, client, directory, audit, cards) for case in cases]
            projections = project_cards(cards, audit)
    rubric = frozen("rubric")
    grade(rows, rubric)
    require(audit.hits == 0, "审计通道内出现金丝雀")
    require(all(audit.scanned[key] for key in ("outbound", "direct", "events", "cards", "logs", "db", "wal")),
            "缺少审计通道")
    results = {"baseline": BASELINE, "sha256": HASHES, "mode": "offline", "live_requests": 0,
               "overlap": rubric["overlap"], "legacy": legacy, "cases": rows, "cards": projections,
               "scans": dict(audit.scanned), "canary_hits": audit.hits, "proposed_plan": PLAN}
    audit.scan("report", results)
    return results


def markdown(result):
    rows, old = result["cases"], result["legacy"]
    cards, scans = result["cards"], result["scans"]
    hot = old["hot"]
    hot_text = ("skipped（缺少索引或离线依赖）" if hot["status"] == "skipped" else
                f"已运行，文档题混合 Top3 为 {hot['summary']['combined']['hybrid']['top3']}/20")
    lines = [
        "# V2.5.7 离线对照评测",
        "",
        f"基线 `{result['baseline']}`。预注册内部留出，非独立盲测。真实 DeepSeek 请求 0 次，费用 0 元。",
        "题面、评分表分开冻结。以下为 LF 文件的 SHA-256。",
        "",
        *[f"- `v257-{k}.json`　`{v}`" for k, v in result["sha256"].items()],
        "",
        "结构性部分重叠如下，三个变体均不增加题数。",
        *[f"- {k}　{v}" for k, v in result["overlap"].items()],
        "",
        "## 旧 30 题回归",
        "",
        f"旧 10 + 20 题仅用于回归。26 道有目标的题中，前三条覆盖 {old['top3']}/26，"
        f"全部返回项覆盖 {old['covered']}/26。另有 {old['clarify']}/4 正确追问。"
        f"降级 {old['degraded']} 题。未通过项为{', '.join(old['misses']) or '零'}。",
        f"chunks.json {'存在' if old['index']['chunks'] else '缺失'}，"
        f"Chroma 索引{'存在' if old['index']['chroma'] else '缺失'}。"
        f"热索引对照 {hot_text}。返回依据的命中不等同于回答实际引用。",
        "",
        "## ① 同文 422 与插件线索",
        "",
        "每格为保留项数 / 有约束的项数 / 有候选来源的项数。三路使用同一错误列表。"
        "03 是合成协议混排，09 是故意配错样本，12 三路均未获得建议。"
        f"普通导入保留 {sum(r['exact_location_pairs'] or 0 for r in rows)} 对原始位置与类型，"
        "仅检验传递是否完整，不作模型定位成绩。",
        "",
        "| 题 | 仅位置及类型 | 默认插件 | 显式允许值 |",
        "|---|---|---|---|",
    ]
    for row in rows:
        cells = []
        for key in ("bare", "default", "explicit"):
            group = row[key]
            count = sum(s != "none" for s in group["sources"])
            cells.append(f"{group['items']}/{group['limits']}/{count}")
        lines.append(f"| {row['id']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "07 的无同名参数、49、79、重复 79 四次 422 正文字节相同。仅单个 79 产生同名查询候选，"
        "经夹具显式确认后合成接口返回 200。12 的前 20 项过滤后无事件，第 21 项单独可采集，普通导入返回 422。",
        "",
        "## ② 固定单工具 F 与双工具 A",
        "",
        "C 表示约束，S 表示规则或章节，数字为本侧错误序号。F 强制工具名，模拟选择首个可查项。"
        "A 由脚本指定合法动作，回放真实 SDK 协议。覆盖分子为工具结果含有的预注册事实数，"
        "不代表模型自主选择、最终回答引用或回答质量。脚本有意选择预期依据，不能用差值宣称提效。",
        "",
        "| 题 | A 可用 | F 回放 | A 回放 | F 事实 | A 事实 | A 终态 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        t = row["tools"]
        def coverage(group):
            return f"{t[group + '_required']}/{t['required']}" if t["required"] else "—"
        route = "入口拒收" if row["id"] == "12" else t["route"]
        lines.append(f"| {row['id']} | {','.join(t['allowed']) or '—'} | {t['F'] or '—'} | "
                     f"{','.join(t['A']) or '—'} | {coverage('F')} | {coverage('A')} | {route} |")
    lines += [
        "",
        "01 的字符串定义同时开放 C1/S1，F 查 C1。03 导入是 C4，插件过滤后为 C3。"
        "06 有定义开放 C1/S1，去定义仅 S1。双缺仍为 degraded，保留一条 missing 规则。"
        "09 固定工具仍会看到矛盾项，自选仅开放第 2 项。10 两步后第 1 项未查。",
        "批量、重复、越界和超时均触发回退，无重试。04 写入异接口已复测笔记后手动查询命中一条，"
        "空库与有笔记时 F/A 的完整请求体和 D 构造体分别逐字节一致。allow_history 被 422 拒绝。",
        "",
        "## ③ 直接问 D 的请求隔离",
        "",
        "| 检查 | 结果 |",
        "|---|---|",
        f"| 匿名构造 | {sum(bool(r['tools']['D_rows']) for r in rows)} 题有可见序号，12 被入口拒收 |",
        "| 计划中的 8 个主快照 | D、F、A 的首轮错误序号、位置类别和规范码一致 |",
        "| D 的工具、资料、候选、历史 | 均未附加 |",
        "| 真实选择质量、回答正确率、付费 token 和网络耗时 | 未测 |",
        "",
        "## ④ 静态预演与真实本机工作流",
        "",
        f"Node 直跑投影共 {scans['cards']} 张，导入 {cards['import']}、插件 {cards['plugin']}、"
        f"问答 {cards['paste']}。问答返回 503 的题为 "
        f"{', '.join(r['id'] for r in rows if r['paste_http'] == 503) or '无'}，未合成替代卡片。"
        "未启动浏览器。预演、工作流单独显式运行，selector 未接云端。",
        "",
        "| 题 | 预演停止码 | 候选静态检查 | 确认后合成接口（子集 / 全选） | 离线总毫秒 |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        p = row["pipeline"]
        steps = " → ".join(r["check"]["static"] for r in p["rounds"]) or "—"
        w = p.get("workflow")
        actual = f"{w['subset']['fixture']} / {w['full']['fixture']}" if w else "—"
        lines.append(f"| {row['id']} | {p['stop']} | {steps} | {actual} | {row['elapsed_ms']} |")
    lines += [
        "",
        "02 的 UUID 格式进入 skipped。附长度约束的预演停于 partial，只含 format 时更早停于 check_request，"
        "单独映射 uuid_parsing 得 unsupported_rule。11 路径草稿 20 新增 minimum，第二轮采用 45，"
        "批标保持冻结。05/11 均使用临时 SQLite 和真实 LangGraph，重启重绑通过，"
        "取消后恢复 409，并发同键 202、异键 409，完成后同键仅重发回执。"
        "两题的子集确认虽完成，静态仍未通过。离线耗时含夹具和分支检查，不比较服务速度。",
        "",
        "**四项边界**　引用覆盖仅列可用事实，真实回答引用未测。静态通过仅表示已覆盖的约束成立。"
        "新题均未运行内置订单复测，表中 200 只属于合成接口。真实业务修复成功率未验证。",
        "",
        "## 隐私与复现",
        "",
        f"金丝雀命中 {result['canary_hits']}。扫描次数含变体和错误分支，"
        + "、".join(f"{k} {n}" for k, n in sorted(scans.items())) + "。另扫描输出 JSON 与 Markdown。"
        "08 的注入文本和敏感词未越过受审计边界。这仅验证已布置的标记，未测真实模型的注入抵抗能力。",
        "在独立环境执行 `python eval_v257.py` 查看结果。另存时用 `--output-dir 新目录`，拒绝覆盖。"
        "冻结输入与评分摘要不随耗时变化。`--check-live-plan` 仅打印计划。",
        "",
        "## 人工错例复核（待填写）",
        "",
        "| 题号 | 可见线索 | 预期与禁项 | 实际步骤及引用 | 静态与复测差异 | 归因 | 复核人及裁决 |",
        "|---|---|---|---|---|---|---|",
        "| | | | | | | |",
        "",
        "## Phase 2 建议（待批准）",
        "",
        "先 1 次 auto 裸 JSON 探针，再做 01/05/11 冒烟，累计最多 19 次。通过后补齐其余 5 题，"
        "不重复前题，含探针累计最多 49 次、估算 147000 token。建议 3 元及 49 次双限，"
        "金额需以供应方限额和账单为准。缺 usage、超预算或协议异常立即停止，零重试。"
        "本版仅预留计量器和显式探针入口，没有自动批跑。",
    ]
    return "\n".join(lines) + "\n"


def artifacts(results):
    files = {"v257-offline-results.json": json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
             "v257-offline-report.md": markdown(results)}
    audit = Audit()
    for data in files.values():
        audit.scan("report", data.encode())
    return files


def save_new(directory, files):
    directory.mkdir(parents=True, exist_ok=True)
    if any((directory / name).exists() for name in files):
        raise FileExistsError("报告已存在，请改用新的输出目录")
    for name, content in files.items():
        with (directory / name).open("x", encoding="utf-8", newline="\n") as out:
            out.write(content)


def probe(meter, key):
    """One synthetic readiness probe only. No batch dispatch in Phase 1."""
    from tool_calling import MODEL, TOOL
    from tool_protocol import Clarify, strict_json_loads
    expected = {"route": "clarify", "error_index": 1, "need": "detail"}
    with meter.client(api_key=key, base_url="https://api.deepseek.com", timeout=8, max_retries=0,
                      http_client=httpx2.Client(follow_redirects=False, timeout=8)) as client:
        reply = client.chat.completions.create(
            model=MODEL, tools=[TOOL], tool_choice="auto", max_tokens=256,
            extra_body={"thinking": {"type": "disabled"}},
            messages=[{"role": "user", "content": "无可查信息。不要调用工具，仅返回裸 JSON " + encode(expected)}])
    try:
        require(len(reply.choices) == 1 and reply.choices[0].finish_reason == "stop"
                and not reply.choices[0].message.tool_calls, "探针失败")
        parsed = strict_json_loads(reply.choices[0].message.content)
        require(Clarify.model_validate(parsed, strict=True).model_dump() == expected, "探针失败")
    except Exception:
        meter.stopped = True
        raise RuntimeError("探针协议不符") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description="V2.5.7 离线评测，默认仅输出到终端")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check-live-plan", action="store_true", help="只打印待审批额度，不联网")
    modes.add_argument("--live", action="store_true", help="需单独授权，仅一次付费探针，无批跑")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    if args.check_live_plan:
        print(encode(PLAN))
        return
    if args.live:
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key or args.max_requests is None or not 1 <= args.max_requests <= 49:
            parser.error("探针需要显式 --max-requests 1..49 和环境密钥")
        meter = Meter(args.max_requests, OpenAI)
        try:
            probe(meter, key)
        except Exception:
            parser.error("探针已停止，禁止自动重试")
        print(encode({"requests": meter.requests, "prompt": meter.prompt, "completion": meter.completion}))
        return
    if args.max_requests is not None:
        parser.error("离线模式不接收请求额度")
    files = artifacts(evaluate())
    if args.output_dir is not None:
        save_new(args.output_dir, files)
    print(files["v257-offline-report.md"])


if __name__ == "__main__":
    main()
