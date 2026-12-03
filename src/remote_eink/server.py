import time
from contextlib import suppress
from threading import Event, Lock, Semaphore, Thread
from typing import override

from loguru import logger

from remote_eink.app import DEFAULT_SHUTDOWN_TIMEOUT, destroy_app
from remote_eink.multiprocess import _validate_timeout

try:
    import requests
    from cheroot import wsgi
    from cheroot.server import HTTPConnection
    from flask import Flask
except ImportError:
    logger.error('"webserver" extra not installed')
    raise

_DEFAULT_START_TIMEOUT = 30.0
_DEFAULT_STOP_TIMEOUT = 60.0


class _HTTPConnection(HTTPConnection):
    @override
    def close(self):
        # Cheroot never closes wfile. If a client disconnected mid-response, its buffer still holds unsent bytes,
        # which the garbage collector later tries to flush to the closed socket ("Bad file descriptor" noise).
        # Flush now while the socket is open; if the peer has gone, the data is unsendable, so drop it.
        with suppress(OSError):
            self.wfile.close()
        super().close()


class _WSGIServer(wsgi.Server):
    ConnectionClass = _HTTPConnection

    @staticmethod
    @override
    def bind_socket(socket_, bind_addr):
        # Cheroot's bind() has not assigned self.socket yet if bind_socket fails.
        try:
            socket_.bind(bind_addr)
            return socket_
        except BaseException:
            socket_.close()
            raise


def _url(interface: str, port: int) -> str:
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(interface, interface)
    return f"http://{'[' + host + ']' if ':' in host else host}:{port}"


class Server:
    """A WSGI server with bounded startup and shutdown."""

    @property
    def url(self) -> str:
        return _url(self.interface, self.port)

    def __init__(self, app: Flask, interface: str, port: int):
        self.app = app
        self.interface = interface
        self.port = port
        self.server_set = Semaphore(0)
        self.server: wsgi.Server | None = None
        self.thread: Thread | None = None
        self.error: BaseException | None = None
        self._stopping = Event()
        self._stop_lock = Lock()
        self._stop_thread: Thread | None = None
        self._stop_error: Exception | None = None

    def _stop_wsgi(self):
        try:
            if self.server is not None:
                self.server.stop()
        except Exception as error:
            self._stop_error = error

    def stop(self, timeout_in_seconds: float = _DEFAULT_STOP_TIMEOUT):
        """Stop the app and HTTP workers within one deadline, or raise TimeoutError."""
        _validate_timeout(timeout_in_seconds)
        deadline = time.monotonic() + timeout_in_seconds
        self._stopping.set()
        errors = []
        try:
            # Closing IPC first releases HTTP workers blocked on a failed receiver.
            destroy_app(self.app, timeout_in_seconds=min(DEFAULT_SHUTDOWN_TIMEOUT, timeout_in_seconds / 2))
        except Exception as error:
            errors.append(error)
        if not self._stop_lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError("Timed out waiting for server shutdown lock")
        try:
            retry_stop = (
                self._stop_thread is not None and not self._stop_thread.is_alive() and self._stop_error is not None
            )
            if self.server is not None and (self._stop_thread is None or retry_stop):
                self._stop_error = None
                self.server.shutdown_timeout = max(0.001, deadline - time.monotonic())
                # Cheroot can perform an unbounded final worker join internally.
                self._stop_thread = Thread(target=self._stop_wsgi, name="remote-eink-http-stop", daemon=True)
                self._stop_thread.start()
            for thread in (self._stop_thread, self.thread):
                if thread is not None:
                    thread.join(max(0, deadline - time.monotonic()))
                    if thread.is_alive():
                        errors.append(TimeoutError(f"{thread.name} did not stop before the shutdown deadline"))
            if self._stop_error is not None:
                errors.append(self._stop_error)
        finally:
            self._stop_lock.release()
        if len(errors) == 1:
            raise errors[0]
        if errors:
            raise ExceptionGroup("Server shutdown failed", errors)


def run(app: Flask, *, interface: str = "0.0.0.0", port: int = 8080, server: Server | None = None):
    """Serve requests, reporting worker startup failures to start()."""
    owns_server = server is None
    if server is None:
        server = Server(app, interface, port)
    signalled = False
    try:
        wsgi_server = _WSGIServer((interface, port), app)
        server.server = wsgi_server
        wsgi_server.prepare()
        logger.info("HTTP server listening on {}:{}", interface, wsgi_server.bind_addr[1])
        server.server_set.release()
        signalled = True
        if server._stopping.is_set():
            wsgi_server.stop()
            return
        wsgi_server.serve()
    except BaseException as error:
        server.error = error
        if owns_server:
            raise
    finally:
        if not signalled:
            server.server_set.release()
        if owns_server:
            server.stop()
        if signalled:
            logger.info("HTTP server stopped")


def start(
    app: Flask, *, interface: str = "0.0.0.0", port: int = 8080, timeout_in_seconds: float = _DEFAULT_START_TIMEOUT
) -> Server:
    """Start the server, cleaning up resources if startup or readiness fails."""
    _validate_timeout(timeout_in_seconds)
    deadline = time.monotonic() + timeout_in_seconds
    server = Server(app, interface, port)
    thread = Thread(
        target=run,
        kwargs=dict(app=app, server=server, interface=interface, port=port),
        name="remote-eink-http",
        daemon=True,
    )
    server.thread = thread
    thread.start()
    try:
        if not server.server_set.acquire(timeout=timeout_in_seconds):
            raise TimeoutError("Timed out waiting for the server worker to start")
        if server.error is not None:
            raise RuntimeError("Server worker failed to start") from server.error
        if server.server is None:
            raise RuntimeError("Server worker exited without creating a server")
        # Cheroot may replace port=0 with the port actually selected by the OS.
        server.port = server.server.bind_addr[1]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Server startup exceeded its deadline")
        _wait_until_responds(interface, server.port, remaining)
        return server
    except BaseException as error:
        try:
            server.stop(DEFAULT_SHUTDOWN_TIMEOUT)
        except Exception as cleanup_error:
            error.add_note(f"Server cleanup also failed: {cleanup_error}")
        raise


def _wait_until_responds(interface: str, port: int, timeout_in_seconds: float = _DEFAULT_START_TIMEOUT):
    """Retry connection and read timeouts until the readiness deadline."""
    _validate_timeout(timeout_in_seconds)
    url = _url(interface, port)
    deadline = time.monotonic() + timeout_in_seconds
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            with requests.head(url, timeout=min(1.0, remaining)) as response:
                if 200 <= response.status_code <= 500:
                    return
        except requests.exceptions.ConnectionError, requests.exceptions.Timeout:
            pass
        time.sleep(max(0, min(0.05, deadline - time.monotonic())))
    raise TimeoutError(f"Could not connect to: {url}")
