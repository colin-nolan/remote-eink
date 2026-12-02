import socket
import struct
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from multiprocessing import get_context
from threading import Event, Lock, Thread
from typing import override

from remote_eink.images import FunctionBasedImage, ImageType
from remote_eink.multiprocess import CommunicationError, CommunicationPipe, RemoteRequestError, RequestTimeoutError


def _request_from_child(sender, results):
    try:
        offset = 7
        results.send(sender.communicate(lambda value: value + offset, 5))
    finally:
        results.close()


class TestCommunicationPipe(unittest.TestCase):
    @override
    def setUp(self):
        self.pipe = CommunicationPipe()
        self.receiver_thread = Thread(target=self.pipe.receiver.run, daemon=True)
        self.receiver_thread.start()

    @override
    def tearDown(self):
        self.pipe.close()
        self.receiver_thread.join(timeout=5)
        self.assertFalse(self.receiver_thread.is_alive())

    def test_nested_closure_with_arguments(self):
        offset = 7
        result = self.pipe.sender.communicate(lambda value, *, multiplier: value * multiplier + offset, 5, multiplier=3)
        self.assertEqual(22, result)

    def test_image_callback_round_trip(self):
        data = b"image data"
        image = FunctionBasedImage("image-id", lambda: data, ImageType.PNG, metadata={"rotation": 90})
        result = self.pipe.sender.communicate(lambda value: value, image)
        self.assertEqual(image.identifier, result.identifier)
        self.assertEqual(data, result.data)
        self.assertEqual(image.metadata, result.metadata)
        self.assertEqual(image.type, result.type)

    def test_remote_exception_and_subsequent_request(self):
        def fail():
            raise ValueError("remote failure")

        with self.assertRaisesRegex(ValueError, "remote failure"):
            self.pipe.sender.communicate(fail)
        self.assertEqual(42, self.pipe.sender.communicate(lambda: 42))

    def test_request_from_spawned_process(self):
        context = get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_request_from_child, args=(self.pipe.sender, child))
        process.start()
        child.close()
        try:
            self.assertTrue(parent.poll(15), "Child process did not return a result")
            self.assertEqual(12, parent.recv())
            process.join(timeout=15)
            self.assertEqual(0, process.exitcode)
        finally:
            parent.close()
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            process.close()

    def test_large_request_and_response_round_trip(self):
        data = b"x" * (1024 * 1024)
        self.assertEqual(data, self.pipe.sender.communicate(lambda payload: payload, data))

    def test_concurrent_responses_stay_with_their_requests(self):
        with ThreadPoolExecutor(max_workers=5) as executor:
            results = list(executor.map(lambda value: self.pipe.sender.communicate(lambda x: x * 2, value), range(20)))
        self.assertEqual(list(range(0, 40, 2)), results)

    def test_unserializable_request_does_not_break_the_connection(self):
        with self.assertRaises(TypeError):
            self.pipe.sender.communicate(lambda value: value, Lock())
        self.assertEqual(42, self.pipe.sender.communicate(lambda: 42))


_REQUEST_STARTED = Event()
_RELEASE_REQUEST = Event()


def _stall_request():
    _REQUEST_STARTED.set()
    if not _RELEASE_REQUEST.wait(5):
        raise RuntimeError("Test did not release stalled request")
    return "late response"


def _crash_receiver():
    raise SystemExit("receiver exited")


def _hold_request_lock(sender, results):
    sender._lock.acquire()
    results.send("locked")
    results.close()


class TestCommunicationFailures(unittest.TestCase):
    @override
    def setUp(self):
        self.pipe = CommunicationPipe(request_timeout=0.15)
        self.thread = None
        _REQUEST_STARTED.clear()
        _RELEASE_REQUEST.clear()

    @override
    def tearDown(self):
        _RELEASE_REQUEST.set()
        self.pipe.close()
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.assertFalse(self.thread.is_alive())

    def start_receiver(self):
        self.thread = Thread(target=self.pipe.receiver.run, daemon=True)
        self.thread.start()

    def test_missing_receiver_times_out_and_discards_connection(self):
        started = time.monotonic()
        with self.assertRaises(RequestTimeoutError):
            self.pipe.sender.communicate(lambda: 42)
        self.assertLess(time.monotonic() - started, 2)
        with self.assertRaises(CommunicationError):
            self.pipe.sender.communicate(lambda: "next request")

    def test_blocked_write_obeys_request_deadline(self):
        self.pipe.sender._connection._socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        started = time.monotonic()
        with self.assertRaises(RequestTimeoutError):
            self.pipe.sender.communicate(lambda data: len(data), b"x" * (4 * 1024 * 1024))
        self.assertLess(time.monotonic() - started, 2)

    def test_partial_response_obeys_request_deadline(self):
        def send_partial_response():
            self.pipe.receiver._connection.receive()
            self.pipe.receiver._connection._socket.sendall(struct.pack("!Q", 1000) + b"x")
            _RELEASE_REQUEST.wait(2)

        self.thread = Thread(target=send_partial_response, daemon=True)
        self.thread.start()
        with self.assertRaises(RequestTimeoutError):
            self.pipe.sender.communicate(lambda: 42)

    def test_receiver_crash_returns_connection_error(self):
        self.start_receiver()
        with self.assertRaises(CommunicationError):
            self.pipe.sender.communicate(_crash_receiver)

    def test_closed_receiver_returns_connection_error(self):
        self.pipe.receiver.close()
        with self.assertRaises(CommunicationError):
            self.pipe.sender.communicate(lambda: 42)

    def test_late_response_cannot_be_reused(self):
        self.start_receiver()
        with self.assertRaises(RequestTimeoutError):
            self.pipe.sender.communicate(_stall_request)
        self.assertTrue(_REQUEST_STARTED.is_set())
        _RELEASE_REQUEST.set()
        with self.assertRaises(CommunicationError):
            self.pipe.sender.communicate(lambda: "new response")

    def test_lock_timeout_does_not_discard_a_healthy_connection(self):
        self.start_receiver()
        self.pipe.sender._lock.acquire()
        try:
            with self.assertRaisesRegex(RequestTimeoutError, "lock"):
                self.pipe.sender.communicate(lambda: 42)
        finally:
            self.pipe.sender._lock.release()
        self.assertEqual(42, self.pipe.sender.communicate(lambda: 42))

    def test_dead_client_holding_request_lock_cannot_block_forever(self):
        context = get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_hold_request_lock, args=(self.pipe.sender, child))
        process.start()
        child.close()
        try:
            self.assertTrue(parent.poll(10))
            self.assertEqual("locked", parent.recv())
            process.join(timeout=10)
            self.assertEqual(0, process.exitcode)
            with self.assertRaisesRegex(RequestTimeoutError, "lock"):
                self.pipe.sender.communicate(lambda: 42)
            # Closing must not wait for a lock left held by another process.
            self.pipe.close()
        finally:
            parent.close()
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)
            process.close()

    def test_unserializable_result_is_an_error_and_receiver_remains_usable(self):
        self.start_receiver()
        with self.assertRaises(RemoteRequestError):
            self.pipe.sender.communicate(Lock)
        self.assertEqual(42, self.pipe.sender.communicate(lambda: 42))

    def test_close_is_idempotent_and_closes_both_endpoints(self):
        self.pipe.close()
        self.pipe.close()
        self.assertTrue(self.pipe.sender._connection.closed)
        self.assertTrue(self.pipe.receiver._connection.closed)

    def test_invalid_timeouts_are_rejected(self):
        for timeout in [0, -1, float("inf"), float("nan")]:
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.pipe.sender.communicate(lambda: 42, timeout_in_seconds=timeout)
