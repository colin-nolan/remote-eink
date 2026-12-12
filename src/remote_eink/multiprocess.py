import math
import socket
import struct
import time
from collections.abc import Callable
from contextlib import suppress
from multiprocessing import get_context
from typing import Any

import cloudpickle
from loguru import logger

DEFAULT_REQUEST_TIMEOUT = 90.0
_HEADER = struct.Struct("!Q")


class RequestTimeoutError(TimeoutError):
    """The request could not complete within its deadline."""


class CommunicationError(ConnectionError):
    """The receiver disconnected or returned an invalid response."""


class RemoteRequestError(RuntimeError):
    """The receiver could not serialize a result or exception."""


def _validate_timeout(timeout: float) -> float:
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be a finite positive number")
    return timeout


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RequestTimeoutError("Interprocess request timed out")
    return remaining


class _PipeConnection:
    """A framed socket pair endpoint with deadlines on complete reads and writes.

    Unlike Connection.poll followed by recv_bytes, a deadline also bounds a partial
    frame or a write blocked by a stalled peer. Sockets can be shared by spawn.
    """

    def __init__(self, connection: socket.socket):
        self._socket = connection

    @property
    def closed(self) -> bool:
        return self._socket.fileno() == -1

    def send(self, payload: bytes, deadline: float):
        self._socket.settimeout(_remaining(deadline))
        self._socket.sendall(_HEADER.pack(len(payload)) + payload)

    def receive(self, deadline: float | None = None) -> bytes:
        size = _HEADER.unpack(self._read(_HEADER.size, deadline))[0]
        return self._read(size, deadline)

    def _read(self, size: int, deadline: float | None) -> bytes:
        chunks = []
        while size:
            self._socket.settimeout(_remaining(deadline) if deadline is not None else None)
            chunk = self._socket.recv(min(size, 65536))
            if not chunk:
                raise EOFError("Interprocess connection closed")
            chunks.append(chunk)
            size -= len(chunk)
        return b"".join(chunks)

    def close(self):
        # shutdown wakes blocked readers/writers, including copies in child processes.
        with suppress(OSError):
            self._socket.shutdown(socket.SHUT_RDWR)
        self._socket.close()


class RequestReceiver:
    """Execute requests until the pipe closes or a worker fails."""

    RUN_POISON = "+kill"

    def __init__(self, connection: _PipeConnection, request_timeout: float = DEFAULT_REQUEST_TIMEOUT):
        self._connection = connection
        self._request_timeout = _validate_timeout(request_timeout)

    def run(self):
        try:
            while True:
                received = cloudpickle.loads(self._connection.receive())
                if received == self.RUN_POISON:
                    return
                callable, args, kwargs = received
                try:
                    response = (callable(*args, **kwargs), False)
                except Exception as error:
                    response = (error, True)
                try:
                    payload = cloudpickle.dumps(response)
                except Exception as error:
                    payload = cloudpickle.dumps(
                        (RemoteRequestError(f"Cannot serialize remote response: {error}"), True)
                    )
                self._connection.send(payload, time.monotonic() + self._request_timeout)
        except EOFError, OSError:
            # Closing either endpoint interrupts idle reads and blocked writes.
            pass
        finally:
            self.close()

    def close(self):
        self._connection.close()


class RequestSender:
    """Serialize access to a shared pipe and bound the whole wire exchange."""

    def __init__(self, connection: _PipeConnection, request_timeout: float = DEFAULT_REQUEST_TIMEOUT):
        self._connection = connection
        self._request_timeout = _validate_timeout(request_timeout)
        self._lock = get_context("spawn").Lock()

    def communicate(self, callable: Callable, *args, timeout_in_seconds: float | None = None, **kwargs) -> Any:
        timeout = self._request_timeout if timeout_in_seconds is None else _validate_timeout(timeout_in_seconds)
        deadline = time.monotonic() + timeout
        payload = cloudpickle.dumps((callable, args, kwargs))
        if not self._lock.acquire(timeout=_remaining(deadline)):
            raise RequestTimeoutError("Timed out waiting for the interprocess request lock")
        try:
            try:
                self._connection.send(payload, deadline)
                response = self._connection.receive(deadline)
                result, raised = cloudpickle.loads(response)
            except TimeoutError as error:
                self.close()
                logger.warning("Interprocess request timed out after {}s; connection discarded", timeout)
                raise RequestTimeoutError("Interprocess request timed out; connection discarded") from error
            except Exception as error:
                self.close()
                logger.warning("Interprocess communication failed; connection discarded: {}", error)
                raise CommunicationError(
                    "Interprocess receiver disconnected or returned an invalid response"
                ) from error
            if raised:
                raise result
            return result
        finally:
            self._lock.release()

    @property
    def closed(self) -> bool:
        """Whether the connection has been closed (e.g. discarded after a failed request), so no request can be sent."""
        return self._connection.closed

    def close(self):
        # Do not acquire the request lock: shutdown must also interrupt an in-flight request.
        self._connection.close()

    def stop_receiver(self):
        self.close()


class CommunicationPipe:
    """A local, process-shareable pipe for cloudpickle requests and responses."""

    @property
    def sender(self) -> RequestSender:
        return self._sender

    @property
    def receiver(self) -> RequestReceiver:
        return self._receiver

    def __init__(self, request_timeout: float = DEFAULT_REQUEST_TIMEOUT):
        _validate_timeout(request_timeout)
        parent, child = socket.socketpair()
        self._receiver = RequestReceiver(_PipeConnection(parent), request_timeout)
        self._sender = RequestSender(_PipeConnection(child), request_timeout)

    def close(self):
        self._sender.close()
        self._receiver.close()
