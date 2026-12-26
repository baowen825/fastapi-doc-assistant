"""Local, single-process graph. Only opaque references and fixed flags cross node boundaries."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import ContextVar
import json
import logging
import os
import secrets
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import TypedDict

from fastapi import HTTPException

from multi_tools import explain_with_tools
from preview_evidence import Halt
from preview_protocol import PreviewResult
from repair_copy import Change, CopyInput, build_copy, check_scalar
from repair_preview import _prepare, preview_repairs
from tool_calling import LookupConsent
from tool_protocol import FIELD, SEARCH
from workflow_protocol import binding, digest, reject
from workflow_store import Store, receipt, RESUME_SECONDS, START_SECONDS, TERMINAL

MAX_HANDLES = 32
SLOTS = 4
_IN_NODE = ContextVar("in_workflow_node", default=False)


def _safe_log(record):
    # In particular, TestClient logs the full order URL including query values at INFO.
    if _IN_NODE.get():
        return False
    if record.name in ("uvicorn.access", "httpx", "httpx2"):
        return "/ask/repair/workflows" not in record.getMessage()
    return True


def disable_tracing():
    for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"):
        os.environ[name] = "false"
    for name in ("uvicorn.access", "httpx", "httpx2", "openai._base_client", "openai._response",
                 "httpcore.connection", "httpcore.http11", "httpcore2.connection", "httpcore2.http11"):
        logging.getLogger(name).addFilter(_safe_log)


class State(TypedDict, total=False):
    ref: str
    failed: bool
    ticket: str


def config(tid):
    return {"configurable": {"thread_id": tid}, "callbacks": [], "recursion_limit": 12}


def compile_graph(service):
    # Lazy import: the other endpoints must also work without LangGraph installed.
    disable_tracing()
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langsmith import tracing_context

    service.command = Command
    service.tracing = tracing_context
    service.saver = SqliteSaver(service.connection)
    service.saver.setup()

    def protected(step):
        def node(state):
            token = _IN_NODE.set(True)
            try:
                job = service.lookup(state["ref"])
                job.check()
                step(job, state)
                job.check()
                return {"failed": False}
            except Exception:
                # LangGraph may persist exception details as pending writes.
                return {"failed": True}
            finally:
                _IN_NODE.reset(token)
        return node

    def wait_approval(state):
        # On resume the whole node runs again. No I/O, accounting or validation here.
        return {"ticket": interrupt({"stage": "review"})}

    graph = StateGraph(State)
    graph.add_edge(START, "freeze")
    for name, fn, following in [
        ("freeze", Job.freeze, "evidence"), ("evidence", Job.evidence, "preview"),
        ("preview", Job.preview, "wait_approval"), ("verify", Job.verify, "copy")
    ]:
        graph.add_node(name, protected(fn))
        graph.add_conditional_edges(name, lambda state: "stop" if state["failed"] else "next",
                                    {"stop": END, "next": following})
    graph.add_node("wait_approval", wait_approval)
    graph.add_edge("wait_approval", "verify")
    graph.add_node("copy", protected(Job.copy))
    graph.add_edge("copy", END)
    return graph.compile(checkpointer=service.saver)


def choices(data, preview, plan, options, row):
    """Rebuild the exact recommendation without running the graph, a model or TestClient."""
    drafts = {d.error_index: d.value for d in data.drafts}
    result = {}
    if preview.status != "review" or not preview.review.recommended_round:
        reject(409)
    for item in preview.review.items:
        index, op = item.error_index, item.recommended
        suggestion = plan["suggestions"][index-1]
        if not item.editable or not options[index].editable:
            reject(409)
        if op == "user_draft" and index in drafts:
            value = drafts[index]
        elif op in ("use_same_name_query", "stringify_number") and op in options[index].allowed_ops:
            value = suggestion["candidate"]
        else:
            reject(409)
        check_scalar(suggestion, value)
        result[index] = dict(target=suggestion["target"], state=suggestion["state"],
                             old=suggestion.get("old"), value=value)
    revision = digest(row["salt"], row["input_hash"], preview.model_dump(), result)
    return revision, result


class Job:
    """One invocation only. Drop the entire handle when pausing, stopping or returning."""
    def __init__(self, store, row, request, deadline):
        self.store, self.row, self.request, self.deadline = store, row, request, deadline
        self.data = request.input
        self.reason = "unavailable"
        self.summary = {"evidence": None}
        self.result = None

    def check(self):
        if monotonic() >= self.deadline:
            self.reason = "timeout"
            raise TimeoutError
        self.store.check(self.store.read(self.row["id"]), self.row)

    def freeze(self, state):
        if self.row["phase"] != "preparing":
            raise ValueError
        self.reason = "input"
        self.data = self.data.model_copy(deep=True)
        self.data.original = self.data.original.model_copy(update={"use_model": False})
        self.plan, self.options = _prepare(self.data, self.data.original)
        if self.plan["skipped"]:
            raise ValueError
        if monotonic() >= self.deadline - 40:
            self.reason = "timeout"
            raise TimeoutError
        self.reason = "unavailable"

    def evidence(self, state):
        if not self.request.confirm_evidence_cloud:
            return
        self.reason = "evidence"
        self.store.reserve(self.row, "evidence")

        def spend(number):
            if not 1 <= number <= 3:
                raise ValueError
            self.store.reserve(self.row, f"model-{number}")

        evidence = explain_with_tools(self.plan["suggestions"], LookupConsent(confirm_cloud=True),
                                      self.check, reserve_request=spend)
        trace = evidence["tool"]
        if trace["status"] == "fallback" or evidence["route"] == "clarify":
            raise ValueError
        # Retain only the controlled steps, never the answer or call arguments.
        steps = []
        for step in trace.get("steps", ()):
            if (step["name"] not in (FIELD, SEARCH) or step["status"] not in ("ok", "degraded", "empty")
                    or type(step["error_index"]) is not int or step["error_index"] not in self.options
                    or len(steps) >= 2):
                raise ValueError
            steps.append({k: step[k] for k in ("name", "error_index", "status")})
        self.summary["evidence"] = {"model_requests": int(trace["model_requests"]),
                                    "tool_calls": int(trace["tool_calls"]), "steps": steps}

    def preview(self, state):
        self.store.reserve(self.row, "preview")
        self.reason = "preview"
        result = PreviewResult.model_validate(preview_repairs(
            self.data, check_current=self.check).model_dump())
        if result.status != "review":
            self.reason = result.stop_reason
            raise ValueError
        self.revision, _ = choices(self.data, result, self.plan, self.options, self.row)
        self.summary["preview"] = result.model_dump()

    def verify(self, state):
        if self.row["phase"] != "finalizing" or state["ticket"] != self.row["claim"]:
            raise ValueError
        if binding(self.row["salt"], self.data) != self.row["input_hash"]:
            raise ValueError
        self.store.reserve(self.row, "copy")

    def copy(self, state):
        self.reason = "copy"
        changes = [Change(**self.edits[a.error_index], confirmed=a.confirmed)
                   for a in self.request.approvals]
        self.check()
        self.result = build_copy(CopyInput(original=self.data.original, changes=changes, demo=self.data.demo))
        static = self.result["static"]["after"]["status"]
        replay = self.result["replay"]
        self.outcome = {"static": static, "demo": str(replay["after"]["status"]) if replay else "not_run",
                        "selected": len(changes), "total": len(self.edits)}
        if static not in ("passed", "invalid", "partial") or self.outcome["demo"] not in ("200","422","not_run"):
            raise ValueError


class Engine:
    def __init__(self, directory):
        self.store = Store(directory)
        self.handles = {}
        self.executing = set()
        self.lock = Lock()
        self.slots = BoundedSemaphore(SLOTS)
        self.pool = ThreadPoolExecutor(max_workers=SLOTS, thread_name_prefix="local-workflow")
        self.connection = self.store.connect()
        self.connection.row_factory = None
        try:
            self.graph = compile_graph(self)
            self.sweep(startup=True)
        except Exception:
            self.close()
            raise

    def close(self):
        self.pool.shutdown(wait=True)
        self.connection.close()

    def lookup(self, tid):
        with self.lock:
            return self.handles[tid]

    def cleanup(self, row):
        if not row["needs_cleanup"]:
            return
        with self.lock:
            self.handles.pop(row["tid"], None)
            running = row["tid"] in self.executing
        try:
            self.saver.delete_thread(row["tid"])
            if not running:  # Repeat after the last possible late checkpoint write.
                self.store.cleaned(row["id"])
        except Exception:
            pass  # Durable needs_cleanup flag is cleared only after deletion succeeds.

    def paused(self, row):
        with self.tracing(enabled=False):
            snapshot = self.graph.get_state(config(row["tid"]))
        if (snapshot.next != ("wait_approval",) or len(snapshot.interrupts) != 1
                or snapshot.values.get("ref") != row["tid"]):
            return None
        return snapshot.config["configurable"]["checkpoint_id"]

    def sweep(self, *, startup=False):
        for row in self.store.sweep(startup=startup):
            if row["phase"] == "awaiting_confirmation":
                if self.paused(row) == row["checkpoint"] and row["checkpoint"]:
                    continue
                self.store.corrupt_pause(row)
                row = self.store.read(row["id"])
            self.cleanup(row)
        if startup:
            with closing(self.store.connect()) as db:
                stray = db.execute("""SELECT thread_id FROM checkpoints UNION SELECT thread_id FROM writes
                                      EXCEPT SELECT tid FROM wf_runs""").fetchall()
            for (tid,) in stray:
                self.saver.delete_thread(tid)

    def status(self, run, owner):
        row = self.store.read(run, owner)
        result = receipt(row)
        if row["phase"] not in TERMINAL and self.store.clock() >= row["expires"]:
            result.update(workflow_status="expired", phase="expired", version=row["version"]+1, review=None)
        return result

    def _invoke(self, job):
        row = job.row
        tid = row["tid"]
        resuming = row["phase"] == "finalizing"
        try:
            with self.lock:
                if len(self.handles) >= MAX_HANDLES or tid in self.executing:
                    job.reason = "capacity"
                    raise RuntimeError
                self.handles[tid] = job
                self.executing.add(tid)
            try:
                job.check()
                payload = self.command(resume=row["claim"]) if resuming else {"ref": tid, "failed": False}
                with self.tracing(enabled=False):
                    output = self.graph.invoke(payload, config(tid), durability="sync")
                job.check()
                if output.get("failed"):
                    raise ValueError
                if not resuming:
                    checkpoint = self.paused(row)
                    if not checkpoint:
                        raise ValueError
            finally:
                with self.lock:
                    self.handles.pop(tid, None)
                    self.executing.discard(tid)
            job.check()
            if resuming:
                current = self.store.publish(row, "completed", outcome=json.dumps(job.outcome))
            else:
                current = self.store.publish(row, "awaiting_confirmation", checkpoint=checkpoint,
                                             revision=job.revision, summary=json.dumps(job.summary))
        except Exception:
            current = self.store.publish(row, "failed", reason=job.reason)
        self.cleanup(current)
        result = receipt(current)
        if resuming and current["phase"] == "completed":
            result["copy_result"] = job.result
        return result

    def submit(self, operation, *args, reserved=False):
        if not reserved and not self.slots.acquire(blocking=False):
            reject(429)

        def worker():
            try:
                return operation(*args)
            finally:
                self.slots.release()  # Never release on caller timeout.

        try:
            return self.pool.submit(worker)
        except RuntimeError:
            self.slots.release()
            reject(503)

    def start(self, owner, request, started):
        salt = secrets.token_hex(24)
        hashed = binding(salt, request.input)
        deadline = started+START_SECONDS
        capacity = self.slots.acquire(blocking=False)
        created = False
        try:
            row, created = self.store.create(owner, request, hashed, salt, deadline, capacity)
        finally:
            if capacity and not created:
                self.slots.release()
        if created:
            try:
                self.submit(self._invoke, Job(self.store, row, request, deadline), reserved=True)
            except HTTPException:
                self.cleanup(self.store.publish(row, "failed", reason="capacity"))
                raise
        return receipt(row)

    def cancel(self, run, owner, request):
        row, _ = self.store.claim(run, owner, "cancelled", request.expected_version,
                                  digest(request.idempotency_key), digest(request.expected_version))
        self.cleanup(row)
        return receipt(row)

    def _reconstruct(self, row, request, deadline):
        data = request.input
        if (row["revision"] != request.expected_revision
                or binding(row["salt"], data) != row["input_hash"]):
            reject(409)
        try:
            plan, options = _prepare(data, data.original)
            review = PreviewResult.model_validate(json.loads(row["summary"])["preview"])
            revision, edits = choices(data, review, plan, options, row)
        except (ValueError, Halt, KeyError, IndexError, TypeError):
            reject(409)
        if revision != row["revision"] or self.paused(row) != row["checkpoint"]:
            reject(409)
        if monotonic() >= deadline:
            reject(503)
        return edits

    def rebind(self, run, owner, request, started):
        row = self.store.read(run, owner)
        if row["phase"] == "expired" or (row["phase"] not in TERMINAL and row["expires"] <= self.store.clock()):
            reject(410)
        if row["phase"] != "awaiting_confirmation" or request.expected_version != row["version"]:
            reject(409)
        deadline = started+2
        self.submit(self._reconstruct, row, request, deadline).result(timeout=max(0, deadline-monotonic()))
        if self.store.read(run, owner)["version"] != row["version"]:
            reject(409)
        return receipt(row)

    def _resume(self, row, request, deadline, args):
        try:
            edits = self._reconstruct(row, request, deadline)
        except HTTPException as exc:
            # A simultaneous winner can already have deleted this checkpoint.
            if exc.status_code == 409:
                current, replay = self.store.preflight(*args)
                if replay:
                    return receipt(current)
            raise
        # No write transaction (and no consumed claim) until every approval has been checked.
        if any(a.error_index not in edits for a in request.approvals):
            reject(422)
        active, replay = self.store.claim(*args, deadline)
        if replay:
            return receipt(active)
        job = Job(self.store, active, request, deadline)
        job.edits = edits
        return self._invoke(job)

    def resume(self, run, owner, request, started):
        args = (run, owner, "finalizing", request.expected_version, digest(request.idempotency_key),
                digest(request.model_dump(exclude_unset=True)))
        row, replay = self.store.preflight(*args)
        if replay:
            return receipt(row)
        deadline = started+RESUME_SECONDS
        return self.submit(self._resume, row, request, deadline, args).result(timeout=max(0, deadline-monotonic()))
