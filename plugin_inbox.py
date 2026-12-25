"""Ephemeral local FastAPI plugin inbox. Never writes to the case history."""
import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import re
import secrets
from threading import RLock
from time import time

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError

from fastapi_assistant import setup
from fastapi_assistant.events import Diagnostic, MAX_BYTES
from fastapi_assistant.pairing import Pairings, proof, valid_project
from order_example import api as orders, GOOD
from tool_calling import LookupConsent, explain_with_tool
from multi_tools import explain_with_tools
from tool_protocol import plugin_body
from repair import ABSENT, ReportedError, UNKNOWN, propose_field


def demo_events():
    # A new, isolated app and tracker per batch. Never patch the V2.4 app.
    app = FastAPI()
    app.include_router(orders.router)
    captured, bodies = [], []
    tracker = setup(app, send=captured.append, allow_fields={"path.order_id", "query.order_id"})
    with TestClient(app) as client:
        for query in ("", "&order_id=123", "&order_id=456"):
            response = client.post("/orders/abc?page=1" + query, json=GOOD)
            if response.status_code != 422:
                raise HTTPException(503, "订单示例未复现 422。")
            bodies.append(response.content)
    if not tracker.flush(3) or len(captured) != 3 or len(set(bodies)) != 1:
        raise HTTPException(503, "采集结果不完整，请重新触发示例。")
    return captured


def advice(error):
    """Use V2.4 rules for known inputs only. A redacted field is not a missing field."""
    location, *keys = error.loc
    roots = {"path": {}, "query": {}, "body": {}}
    old = ABSENT if error.type == "missing" else UNKNOWN
    if error.value is not None:
        old = error.value
    if location == "path" and error.query_candidate is not None:
        roots["query"][keys[0]] = error.query_candidate
    item = propose_field(ReportedError(type=error.type, loc=error.loc), old, error.constraints, roots)
    if item["state"] == "unknown":
        item["instruction"] = "此处未采集原值，请在项目中核对这个字段和对应的约束。"
    if error.type == "json_invalid":
        item["instruction"] = "请在本机检查请求体的 JSON 语法，原始内容未采集。"
    if item["action"] == "confirm_candidate" and location == "path":
        item["source"] = "query." + keys[0]
    return item


class PluginInbox:
    TTL = 30 * 60
    CAPACITY = 100

    def __init__(self, port, pairs=None, clock=time):
        self.port = port
        self.pairs = pairs or Pairings()
        self.clock = clock
        self._records = {}
        self._lock = RLock()
        self._session = secrets.token_urlsafe(32)
        self.router = self._routes()

    def _prune(self):
        with self._lock:
            cutoff = self.clock() - self.TTL
            for records in self._records.values():
                for key in list(records):
                    if records[key][0] <= cutoff:
                        del records[key]

    async def _sweep(self):
        while True:
            await asyncio.sleep(30)
            self._prune()

    @asynccontextmanager
    async def _lifespan(self, app):
        worker = asyncio.create_task(self._sweep())
        try:
            yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            with self._lock:
                self._records.clear()

    def record(self, project, event):
        with self._lock:
            self._prune()
            rows = self._records.setdefault(project, {})
            if event.diagnostic_id in rows:
                raise HTTPException(409, "故障编号重复。")
            rows[event.diagnostic_id] = (self.clock(), event)
            if len(rows) > self.CAPACITY:
                del rows[next(iter(rows))]

    def _binding(self, name):
        if name == "demo":
            return None
        try:
            pair = self.pairs.get(name)
        except (OSError, ValueError):
            pair = None
        if not pair or pair["port"] != self.port:
            raise HTTPException(404, "项目未配对。")
        return pair["secret"]

    def _project(self, name):
        self._binding(name)
        self._prune()
        return self._records.get(name, {})

    def _local(self, request: Request, response: Response):
        host = request.headers.get("host", "")
        if (not request.client or request.client.host != "127.0.0.1"
                or host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")
                or request.headers.get("origin", f"http://{host}") != f"http://{host}"
                or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
            raise HTTPException(403, "只允许本机工作台。")
        response.headers["Cache-Control"] = "no-store"

    def _ui(self, request: Request):
        token = request.headers.get("x-assistant-session", "").encode()
        if request.headers.get("x-assistant-ui") != "1" or not hmac.compare_digest(token, self._session.encode()):
            raise HTTPException(403, "会话失效，请重新连接本机助手。")

    def _pair(self, request):
        name = request.headers.get("x-project", "")
        try:
            pair = self.pairs.get(name)
        except (OSError, ValueError):
            pair = None
        if not pair or pair["port"] != self.port:
            raise HTTPException(403, "项目未配对。")
        return name, pair["secret"]

    def _routes(self):
        router = APIRouter(prefix="/ask/plugin", dependencies=[Depends(self._local)],
                           include_in_schema=False, lifespan=self._lifespan)

        @router.get("/identity")
        def identity(request: Request):
            _, key = self._pair(request)
            nonce = request.headers.get("x-nonce", "")
            if not re.fullmatch("[0-9a-f]{32}", nonce):
                raise HTTPException(403)
            return Response(status_code=204, headers={
                "X-Proof": proof(key, b"workbench", nonce.encode()), "Cache-Control": "no-store",
            })

        @router.post("/events")
        async def receive(request: Request):
            self._pair(request)
            body = bytearray()
            async for chunk in request.stream():
                if len(chunk) + len(body) > MAX_BYTES:
                    raise HTTPException(413, "故障摘要过大。")
                body.extend(chunk)
            with self._lock:
                project, secret = self._pair(request)
                signature = request.headers.get("x-proof", "").encode()
                if not hmac.compare_digest(proof(secret, b"event", body).encode(), signature):
                    raise HTTPException(403)
                try:
                    packet = Diagnostic.model_validate_json(bytes(body))
                except ValidationError:
                    raise HTTPException(400, "故障摘要格式无效。") from None
                self.record(project, packet)
            return Response(status_code=204)

        @router.get("/session")
        def session(request: Request):
            if request.headers.get("x-assistant-ui") != "1":
                raise HTTPException(403)
            return {"session": self._session, "service": "fastapi-assistant-local-v1"}

        ui = APIRouter(dependencies=[Depends(self._ui)])

        @ui.get("/projects")
        def projects():
            try:
                return ["demo", *self.pairs.names(self.port)]
            except (OSError, ValueError):
                raise HTTPException(503, "本机配对信息暂时无法读取。") from None

        @ui.post("/projects/{name}")
        def pair(name: str):
            if not valid_project(name):
                raise HTTPException(400, "请用小写字母开头，只用小写字母、数字、下划线或短横线，最多 32 位。demo 为保留名。")
            with self._lock:
                try:
                    self.pairs.add(name, self.port)
                except FileExistsError:
                    raise HTTPException(409, "该名称已配对，或已达到 20 个项目的上限。") from None
                except (OSError, ValueError):
                    raise HTTPException(503, "本机配对信息暂时无法更新。") from None
            return projects()

        @ui.delete("/projects/{name}")
        def unpair(name: str):
            if name == "demo":
                raise HTTPException(400, "演示项目不需要配对。")
            with self._lock:
                self._project(name)
                try:
                    self.pairs.remove(name, self.port)
                except (OSError, ValueError, KeyError):
                    raise HTTPException(404, "请重新检查本机配对。") from None
                self._records.pop(name, None)
            return projects()

        @ui.post("/demo")
        def demo():
            batch = demo_events()
            with self._lock:
                for event in batch:
                    self.record("demo", event)
            return {"ids": [e.diagnostic_id for e in batch], "identical_responses": True}

        @ui.get("/projects/{name}/recent")
        def recent(name: str):
            with self._lock:
                return [{"diagnostic_id": e.diagnostic_id, "time": received, "method": e.method,
                         "route": e.route, "loc": e.errors[0].loc, "type": e.errors[0].type,
                         "count": len(e.errors),
                         "example": e.errors[0].query_candidate if name == "demo" else None}
                        for received, e in reversed(self._project(name).values())]

        def current_row(name, identifier):
            with self._lock:
                row = self._project(name).get(identifier)
                if not row:
                    raise HTTPException(404, "未找到该项目的故障，可能已过期或清空。")
                return row

        @ui.post("/projects/{name}/recent/{identifier}/tool")
        def explain(name: str, identifier: str, consent: LookupConsent):
            row = current_row(name, identifier)

            def check_current():
                if current_row(name, identifier) is not row:
                    raise HTTPException(404, "故障已更新，请重新选择。")

            items = [advice(issue) for issue in row[1].errors]
            tool = explain_with_tool(items, consent, check_current)
            check_current()
            return {"suggestions": items, "tool": tool}

        @ui.post("/projects/{name}/recent/{identifier}/tools")
        def select_tools(request: Request, name: str, identifier: str,
                         consent: LookupConsent = Depends(plugin_body)):
            with self._lock:
                row = current_row(name, identifier)
                binding = self._binding(name)

            def check_current():
                self._ui(request)
                with self._lock:
                    if current_row(name, identifier) is not row or self._binding(name) != binding:
                        raise HTTPException(404, "故障或配对已更新，请重新选择。")

            items = [advice(issue) for issue in row[1].errors]
            # No lock while waiting for the model or tools. Recheck even after fallback.
            result = explain_with_tools(items, consent, check_current, started=request.state.tools_started)
            check_current()
            return {"suggestions": items, **result}

        @ui.get("/projects/{name}/recent/{identifier}")
        def detail(name: str, identifier: str):
            received, event = current_row(name, identifier)
            return {"project": name, "time": received, "diagnostic_id": identifier, "method": event.method,
                    "route": event.route, "suggestions": [advice(issue) for issue in event.errors]}

        @ui.delete("/projects/{name}/recent")
        def clear(name: str):
            with self._lock:
                self._project(name).clear()
            return {"cleared": True}

        router.include_router(ui)
        return router
