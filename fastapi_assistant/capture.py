"""Opt-in FastAPI validation observer. No middleware or request-body reads."""
from collections import deque
from threading import Event, Lock, Thread

from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette._utils import is_async_callable

from .events import attach_limits, extract


class Tracker:
    def __init__(self, app, send, capacity):
        if not 1 <= capacity <= 100:
            raise ValueError("queue_size must be between 1 and 100")
        self._app = app
        self._send = send
        self._queue = deque(maxlen=capacity)
        self._lock = Lock()
        self._idle = Event()
        self._idle.set()
        self.dropped = 0

    def submit(self, event):
        with self._lock:
            if len(self._queue) == self._queue.maxlen:
                self.dropped += 1
                return False
            self._queue.append(event)
            if self._idle.is_set():
                self._idle.clear()
                try:
                    Thread(target=self._drain, daemon=True, name="fastapi-assistant").start()
                except RuntimeError:
                    self._idle.set()
                    self._queue.clear()
                    self.dropped += 1
                    return False
        return True

    def _drain(self):
        # Only this worker can touch OpenAPI and the transport. Exit as soon as idle.
        while True:
            with self._lock:
                if not self._queue:
                    self._idle.set()
                    return
                event = self._queue.popleft()
            try:
                packet = attach_limits(event, self._app.openapi())
                if packet is not None:
                    self._send(packet)
                    continue
            except Exception:
                # Avoid printing credentials, payloads or exceptions from the host.
                pass
            with self._lock:
                self.dropped += 1

    def flush(self, timeout=2):
        """Wait for outstanding events in a test or a controlled shutdown only."""
        return self._idle.wait(timeout)


def setup(app, *, project=None, allow_fields=(), include_id=False, queue_size=32, send=None):
    """Install once, after declaring the routes and any custom validation handler."""
    previous = getattr(app.state, "fastapi_assistant", None)
    if previous is not None:
        return previous
    if send is None:
        from .pairing import paired_sender
        send = paired_sender(project)
        if send is None:
            return None
    allowed = frozenset(allow_fields)
    tracker = Tracker(app, send, queue_size)
    original = app.exception_handlers.get(RequestValidationError, request_validation_exception_handler)

    async def observe(request, exc):
        if is_async_callable(original):
            response = await original(request, exc)
        else:
            response = await run_in_threadpool(original, request, exc)
        try:
            packet = extract(request, exc, allowed)
            if (packet is not None and tracker.submit(packet) and include_id
                    and original is request_validation_exception_handler):
                import json
                body = json.loads(response.body)
                body["diagnostic_id"] = packet.diagnostic_id
                response = JSONResponse(body, status_code=response.status_code)
        except Exception:
            # Diagnostics must never replace a host response with a 500.
            pass
        return response

    app.add_exception_handler(RequestValidationError, observe)
    app.state.fastapi_assistant = tracker
    return tracker
