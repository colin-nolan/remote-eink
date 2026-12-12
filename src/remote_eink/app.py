import asyncio
import hmac
import os
import re
import time
from collections.abc import Collection
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, Lock, Thread, current_thread
from typing import Any, cast, override
from uuid import uuid4

import yaml
from a2wsgi import ASGIMiddleware
from a2wsgi.asgi import ASGIResponder
from a2wsgi.asgi_typing import ASGIApp, ReceiveEvent, SendEvent
from connexion.apps.flask import FlaskApp
from connexion.exceptions import OAuthProblem
from connexion.lifecycle import ConnexionRequest, ConnexionResponse
from connexion.middleware import MiddlewarePosition
from connexion.problem import problem
from connexion.security import BearerSecurityHandler
from flask import Flask, Response, current_app
from loguru import logger
from starlette.middleware.cors import CORSMiddleware

from remote_eink.app_data import AppData, apps_data
from remote_eink.controllers.base import DisplayController
from remote_eink.multiprocess import DEFAULT_REQUEST_TIMEOUT, CommunicationError, RequestTimeoutError, _validate_timeout
from remote_eink.resolver import CustomRestResolver

OPEN_API_LOCATION = os.path.join(os.path.dirname(os.path.realpath(__file__)), "openapi.yml")
APP_ID_PROPERTY = "APP_ID"
MAX_PICTURE_EDGE_PROPERTY = "MAX_PICTURE_EDGE"
DEFAULT_SHUTDOWN_TIMEOUT = 5.0
# The characters of a bearer token (RFC 6750), which is what can be sent in the Authorization header.
_API_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9\-._~+/]+=*")


def _load_specification(api_token: str | None) -> dict:
    with open(OPEN_API_LOCATION, "rb") as file:
        specification = yaml.safe_load(file)
    if api_token is None:
        # Without a token, every request is allowed.
        del specification["security"]
    return specification


def _api_token_security_handler(api_token: str) -> type[BearerSecurityHandler]:
    """Security handler that accepts only the given token as a bearer token."""
    expected = api_token.encode()

    def check_token(token: str) -> dict | None:
        # Constant time, so that response times do not give the token away.
        return {} if hmac.compare_digest(token.encode(), expected) else None

    class _ApiTokenSecurityHandler(BearerSecurityHandler):
        @override
        def _resolve_func(self, security_scheme):
            return check_token

    return _ApiTokenSecurityHandler


def _reject_unauthorized(request: ConnexionRequest, error: Exception) -> ConnexionResponse:
    assert isinstance(error, OAuthProblem)
    logger.warning("Rejected {} {}: {}", request.method, request.url, error.detail)
    # A 401 response must name the scheme to authenticate with (RFC 9110).
    return problem(401, "Unauthorized", error.detail, headers={"WWW-Authenticate": "Bearer"})


class _ASGIResponder(ASGIResponder):
    """Let the ASGI app finish when the WSGI server abandons the response (e.g. the client disconnected).

    a2wsgi only hands an ASGI message to the server when the server pulls the next response chunk, so once the server
    stops iterating, the app waits in send() forever. That pins a request executor worker; after a few disconnects
    every worker is pinned and the API stops responding. After abandonment, sends are discarded and receives report a
    disconnect, so the app and its worker run to completion.
    """

    _DISCONNECT: ReceiveEvent = {"type": "http.disconnect"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._abandoned = False

    async def _acquire_unless_abandoned(self) -> bool:
        await self.sync_event_set_lock.acquire()
        if self._abandoned:
            # Pass the lock on so that every coroutine queued for it also returns.
            self.sync_event_set_lock.release()
            return False
        return True

    @override
    async def asgi_receive(self) -> ReceiveEvent:
        if self._abandoned or not await self._acquire_unless_abandoned():
            return self._DISCONNECT
        self.sync_event.set({"type": "receive"})
        return await self.receive_event.wait()

    @override
    async def asgi_send(self, message: SendEvent) -> None:
        if self._abandoned or not await self._acquire_unless_abandoned():
            return
        self.sync_event.set(message)
        await self.send_event.wait()

    def _abandon(self):
        self._abandoned = True
        # Normally the server thread releases the lock once it consumes a message; it never will now.
        if self.sync_event_set_lock.locked():
            self.sync_event_set_lock.release()
        self.send_event.set_nowait()
        self.send_event._set(None)
        self.receive_event._set(self._DISCONNECT)

    @override
    def __call__(self, environ, start_response):
        completed = False
        try:
            yield from super().__call__(environ, start_response)
            completed = True
        finally:
            # Once the app has shut down, its loop is closed and nothing is left waiting.
            if not completed and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self._abandon)


class _ASGIMiddleware(ASGIMiddleware):
    @override
    def __call__(self, environ, start_response):
        return _ASGIResponder(self.app, self.loop, self.wait_time)(environ, start_response)


class _MiddlewareExecutor(ThreadPoolExecutor):
    """Track owned workers without depending on the executor's private thread set."""

    def __init__(self):
        self._workers: set[Thread] = set()
        self._workers_lock = Lock()
        super().__init__(max_workers=10, thread_name_prefix="remote-eink-wsgi", initializer=self._record_worker)

    def _record_worker(self):
        with self._workers_lock:
            self._workers.add(current_thread())

    @property
    def workers(self) -> tuple[Thread, ...]:
        with self._workers_lock:
            return tuple(self._workers)


class _MiddlewareRuntime:
    def __init__(self, app: FlaskApp, request_timeout: float):
        self.closing = False
        self.closed = False
        self._close_lock = Lock()
        self.shutdown_lock = Lock()
        self._shutdown_future: Future[None] | None = None
        self._executor_stopped = Event()
        self._executor_shutdown_thread: Thread | None = None
        self._executor_error: Exception | None = None
        self.loop = asyncio.new_event_loop()
        self.executor = _MiddlewareExecutor()
        # Connexion owns the WSGI-to-ASGI adapter; replace its initially unused
        # executor so we can explicitly stop and join these workers on shutdown.
        inner_adapter = cast(Any, app)._middleware_app.asgi_app
        inner_adapter.executor.shutdown(wait=False)
        inner_adapter.executor = self.executor
        self.thread = Thread(target=self.loop.run_forever, name="remote-eink-asgi", daemon=True)
        self.thread.start()
        self.adapter = _ASGIMiddleware(cast(ASGIApp, app), loop=self.loop, wait_time=request_timeout)

    def close(self, timeout: float):
        deadline = time.monotonic() + timeout
        if not self._close_lock.acquire(timeout=timeout):
            raise TimeoutError("Timed out waiting for middleware shutdown lock")
        try:
            if self.closed:
                return
            self.closing = True
            while True:
                future = self._shutdown_future
                if future is None or (future.done() and (future.cancelled() or future.exception() is not None)):
                    remaining = max(0, deadline - time.monotonic())
                    future = asyncio.run_coroutine_threadsafe(self._finish_requests(remaining), self.loop)
                    self._shutdown_future = future
                try:
                    future.result(timeout=max(0, deadline - time.monotonic()))
                    break
                except TimeoutError:
                    if not future.done() or time.monotonic() >= deadline:
                        raise
                    # A previous attempt can finish timing out just after retry starts.
                    # Give cleanup the remaining budget of this call.
                    self._shutdown_future = None
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(max(0, deadline - time.monotonic()))
            if self.thread.is_alive():
                raise TimeoutError("Middleware event loop did not stop before the shutdown deadline")
            self.loop.close()
            if self._executor_shutdown_thread is not None:
                self._executor_shutdown_thread.join(max(0, deadline - time.monotonic()))
                if self._executor_shutdown_thread.is_alive():
                    raise TimeoutError("Middleware executor shutdown did not finish before the deadline")
            self.closed = True
        finally:
            self._close_lock.release()

    def _stop_executor(self):
        try:
            # The public wait=True API also covers workers still starting up.
            self.executor.shutdown(wait=True, cancel_futures=True)
        except Exception as error:
            self._executor_error = error
        finally:
            self._executor_stopped.set()

    async def _finish_requests(self, timeout: float):
        if self._executor_shutdown_thread is None:
            self._executor_shutdown_thread = Thread(
                target=self._stop_executor, name="remote-eink-wsgi-stop", daemon=True
            )
            self._executor_shutdown_thread.start()
        deadline = self.loop.time() + timeout
        while True:
            tasks = asyncio.all_tasks() - {asyncio.current_task()}
            for task in tasks:
                task.cancel()
            remaining = deadline - self.loop.time()
            if tasks and remaining > 0:
                # Bound cancellation too: a coroutine may suppress CancelledError.
                await asyncio.wait(tasks, timeout=min(0.05, remaining))
            if self._executor_stopped.is_set() and not tasks:
                if self._executor_error is not None:
                    raise self._executor_error
                await self.loop.shutdown_asyncgens()
                return
            if self.loop.time() >= deadline:
                raise TimeoutError("Middleware requests or workers did not stop before the shutdown deadline")
            # Keep the loop alive while workers finish cancelled queue/body operations.
            await asyncio.sleep(0.01)


def create_app(
    display_controllers: Collection[DisplayController],
    *,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    max_picture_edge: int | None = None,
    api_token: str | None = None,
) -> Flask:
    """
    Create an app with a deadline for each interprocess request.
    :param display_controllers: displays to serve
    :param request_timeout: seconds allowed for each interprocess request
    :param max_picture_edge: longest edge, in pixels, of pictures to keep: larger uploads are shrunk to it (see
        `remote_eink.transformers.resize.limit_picture_size`); `None` keeps them as uploaded
    :param api_token: token that every API request must give as `Authorization: Bearer API_TOKEN`; `None` lets any
        request through
    """
    _validate_timeout(request_timeout)
    if max_picture_edge is not None and max_picture_edge < 1:
        raise ValueError(f"Maximum picture edge must be positive: {max_picture_edge}")
    if api_token is not None and not _API_TOKEN_PATTERN.fullmatch(api_token):
        raise ValueError(
            "API token must be letters, digits and - . _ ~ + /, optionally followed by =, such as one made with "
            "`openssl rand -base64 32`"
        )
    app = FlaskApp(__name__)
    app.add_middleware(
        # Connexion asks for a class of ASGI app, but builds it as Starlette middleware is built: with the app it wraps.
        cast(Any, CORSMiddleware),
        position=MiddlewarePosition.BEFORE_EXCEPTION,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_api(
        _load_specification(api_token),
        resolver=CustomRestResolver("remote_eink.api"),
        strict_validation=False,
        security_map=None if api_token is None else {"bearer": _api_token_security_handler(api_token)},
    )
    app.add_error_handler(OAuthProblem, _reject_unauthorized)
    data = AppData(display_controllers, request_timeout=request_timeout)
    try:
        runtime = _MiddlewareRuntime(app, request_timeout)
    except Exception:
        data.destroy()
        raise

    def wsgi_app(environ, start_response):
        if runtime.closing:
            return Response("Application is shutting down", status=503)(environ, start_response)
        return runtime.adapter(environ, start_response)

    app.app.wsgi_app = wsgi_app
    app.app.extensions["remote_eink_runtime"] = runtime
    app.app.extensions["remote_eink_asgi"] = (runtime.loop, runtime.thread)
    app.app.register_error_handler(RequestTimeoutError, lambda error: (str(error), 504))
    app.app.register_error_handler(CommunicationError, lambda error: (str(error), 503))
    identifier = str(uuid4())
    app.app.config[APP_ID_PROPERTY] = identifier
    app.app.config[MAX_PICTURE_EDGE_PROPERTY] = max_picture_edge
    apps_data[identifier] = data
    return app.app


def get_app_data(app: Flask | None = None) -> AppData:
    app = app if app is not None else current_app
    return apps_data[app.config[APP_ID_PROPERTY]]


def destroy_app(app: Flask | None = None, *, timeout_in_seconds: float = DEFAULT_SHUTDOWN_TIMEOUT):
    """Stop owned resources within a shared deadline; repeated calls are safe.

    Python cannot forcibly terminate a running callback thread. A callback that
    does not return causes a TimeoutError; cleanup can be retried after it exits.
    """
    _validate_timeout(timeout_in_seconds)
    app = app if app is not None else current_app
    deadline = time.monotonic() + timeout_in_seconds
    runtime: _MiddlewareRuntime | None = app.extensions.get("remote_eink_runtime")
    if runtime is None:
        return
    if not runtime.shutdown_lock.acquire(timeout=timeout_in_seconds):
        raise TimeoutError("Timed out waiting for application shutdown lock")
    try:
        data = apps_data.get(app.config[APP_ID_PROPERTY])
        if data is None:
            return
        runtime.closing = True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Application shutdown exceeded its deadline")
        errors = []
        try:
            # Reserve time for middleware cleanup even if a callback has stalled.
            data.destroy(remaining / 2)
        except Exception as error:
            errors.append(error)
        try:
            runtime.close(max(0.001, deadline - time.monotonic()))
        except Exception as error:
            errors.append(error)
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Application shutdown failed", errors)
        apps_data.pop(app.config[APP_ID_PROPERTY], None)
        app.extensions.pop("remote_eink_runtime", None)
        app.extensions.pop("remote_eink_asgi", None)
    finally:
        runtime.shutdown_lock.release()
