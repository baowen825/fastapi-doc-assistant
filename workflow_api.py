"""Same-origin, no-store workflow endpoints. Only the outer ASGI application owns the pool."""
import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import secrets
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute

from workflow_engine import Engine, disable_tracing
from workflow_protocol import Cancel, Rebind, Resume, Start, body, digest, reject, schema_for


def directory():
    home = os.getenv("LOCALAPPDATA") or os.getenv("XDG_DATA_HOME") or Path.home()/".local"/"share"
    return os.getenv("WORKFLOW_DIR") or Path(home)/"FastAPI-Doc-Assistant"/"workflows"


async def sweep(engine, stop):
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
            return
        except TimeoutError:
            pass
        try:
            await asyncio.to_thread(engine.sweep)
        except Exception:
            continue  # Retry cleanup on the next pass, never log a path or database error.


@asynccontextmanager
async def workflow_lifespan(app):
    disable_tracing()
    try:
        engine = Engine(directory())
    except Exception:
        yield {"workflows": None}
        return
    stop = asyncio.Event()
    worker = asyncio.create_task(sweep(engine, stop))
    try:
        yield {"workflows": engine}
    finally:
        stop.set()
        try:
            await worker
        finally:
            await asyncio.to_thread(engine.close)


class WorkflowRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def protected(request):
            try:
                authorize(request)
                response = await handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), "Cache-Control": "no-store"}
                raise
            except Exception:
                raise HTTPException(503, "本机工作流暂不可用。", headers={"Cache-Control":"no-store"}) from None
            response.headers["Cache-Control"] = "no-store"
            return response
        return protected


def authorize(request):
    headers = request.headers
    host = headers.get("host", "").lower()
    trusted = os.getenv("WORKFLOW_ORIGIN", "")
    origin = headers.get("origin")
    if origin is not None:
        origin = origin.rstrip("/").lower()
    if not trusted:
        if os.getenv("WORKFLOW_CONTAINER") == "1":
            reject(403)
        if not request.client or request.client.host not in ("127.0.0.1", "::1"):
            reject(403)
        if not re.fullmatch(r"(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?", host):
            reject(403)
        trusted = f"{request.url.scheme}://{host}"
    trusted = trusted.rstrip("/").lower()
    try:
        parsed = urlsplit(trusted)
    except ValueError:
        reject(403)
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.netloc != host or
            parsed.path or parsed.query or parsed.fragment or
            (origin != trusted and (origin is not None or request.method != "GET")) or
            headers.get("sec-fetch-site", "same-origin") != "same-origin" or
            headers.get("x-assistant-ui") != "1"):
        reject(403)
    if getattr(request.state, "workflows", None) is None:
        reject(503)
    request.state.origin = trusted


def owner(request, response=None):
    origin = request.state.origin
    name = "wf_" + digest(origin)[:16]
    token = request.cookies.get(name, "")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        if response is None:
            reject(404)
        token = secrets.token_urlsafe(32)
        response.set_cookie(name, token, httponly=True, samesite="strict",
                            secure=origin.startswith("https:"), path="/ask/repair/workflows")
    return digest(origin, token)


router = APIRouter(prefix="/ask/repair/workflows", route_class=WorkflowRoute, tags=["本地工作流"])


@router.post("/", openapi_extra=schema_for(Start))
def start(request: Request, response: Response, data: Start = Depends(body(Start))):
    result = request.state.workflows.start(owner(request, response), data, request.state.workflow_started)
    response.status_code = 202 if result["workflow_status"] == "running" else 200
    return result


@router.get("/{run_id}")
def status(run_id: str, request: Request):
    return request.state.workflows.status(run_id, owner(request))


@router.post("/{run_id}/rebind", openapi_extra=schema_for(Rebind))
def rebind(run_id: str, request: Request, data: Rebind = Depends(body(Rebind))):
    return request.state.workflows.rebind(run_id, owner(request), data, request.state.workflow_started)


@router.post("/{run_id}/resume", openapi_extra=schema_for(Resume))
def resume(run_id: str, request: Request, response: Response, data: Resume = Depends(body(Resume))):
    result = request.state.workflows.resume(run_id, owner(request), data, request.state.workflow_started)
    response.status_code = 202 if result["workflow_status"] == "running" else 200
    return result


@router.post("/{run_id}/cancel", openapi_extra=schema_for(Cancel))
def cancel(run_id: str, request: Request, data: Cancel = Depends(body(Cancel))):
    return request.state.workflows.cancel(run_id, owner(request), data)
