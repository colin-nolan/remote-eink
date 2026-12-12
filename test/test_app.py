import asyncio
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from threading import Event, Thread
from typing import override
from unittest.mock import PropertyMock, patch

from remote_eink.app import APP_ID_PROPERTY, create_app, destroy_app, get_app_data
from remote_eink.app_data import AppData, apps_data
from remote_eink.multiprocess import CommunicationError


class TestAppLifecycle(unittest.TestCase):
    def test_destroy_stops_middleware_loop(self):
        app = create_app([])
        loop, thread = app.extensions["remote_eink_asgi"]
        try:
            with app.test_client() as client, client.get("/display") as response:
                self.assertEqual(200, response.status_code)
                self.assertEqual([], response.json)
        finally:
            destroy_app(app)
        self.assertFalse(thread.is_alive())
        self.assertTrue(loop.is_closed())
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)


_CALLBACK_STARTED = Event()
_CALLBACK_RELEASE = Event()


def _blocking_callback():
    _CALLBACK_STARTED.set()
    _CALLBACK_RELEASE.wait(5)
    return {}


class TestShutdownFailures(unittest.TestCase):
    @override
    def setUp(self):
        _CALLBACK_STARTED.clear()
        _CALLBACK_RELEASE.clear()
        self.app = create_app([], request_timeout=0.15)
        self.data = get_app_data(self.app)
        self.pipe = self.data.communication_pipe
        self.runtime = self.app.extensions["remote_eink_runtime"]

    @override
    def tearDown(self):
        _CALLBACK_RELEASE.set()
        destroy_app(self.app)

    def test_request_timeout_returns_504_and_later_requests_use_a_new_pipe(self):
        with self.app.test_client() as client:
            with (
                patch.object(AppData, "display_controllers", new_callable=PropertyMock, side_effect=_blocking_callback),
                client.get("/display", buffered=True) as response,
            ):
                self.assertEqual(504, response.status_code)
            self.assertTrue(_CALLBACK_STARTED.is_set())
            # Answered while the timed-out callback is still running.
            with client.get("/display", buffered=True) as response:
                self.assertEqual(200, response.status_code)
        self.assertTrue(self.pipe.sender.closed)
        self.assertIsNot(self.pipe, self.data.communication_pipe)

    def test_closed_pipe_is_not_replaced_once_destroyed(self):
        destroy_app(self.app)
        self.assertTrue(self.pipe.sender.closed)
        with self.assertRaisesRegex(RuntimeError, "destroyed"):
            self.data.communication_pipe

    def test_destroy_stops_receiver_workers_and_closes_connections(self):
        with self.app.test_client() as client, client.get("/display", buffered=True) as response:
            self.assertEqual(200, response.status_code)
        destroy_app(self.app)
        self.assertFalse(self.data._receiver_thread.is_alive())
        self.assertTrue(self.pipe.sender._connection.closed)
        self.assertTrue(self.pipe.receiver._connection.closed)
        self.assertFalse(self.runtime.thread.is_alive())
        self.assertTrue(self.runtime.loop.is_closed())
        self.assertTrue(self.runtime.executor.workers)
        self.assertTrue(all(not worker.is_alive() for worker in self.runtime.executor.workers))
        destroy_app(self.app)
        with self.app.test_client() as client, client.get("/display") as response:
            self.assertEqual(503, response.status_code)

    def test_unconsumed_response_does_not_leave_middleware_workers_running(self):
        response = self.app.test_client().get("/display")
        try:
            destroy_app(self.app)
            self.assertFalse(self.runtime.thread.is_alive())
            self.assertTrue(all(not worker.is_alive() for worker in self.runtime.executor.workers))
        finally:
            response.close()

    def test_stalled_callback_reports_shutdown_timeout_and_can_be_cleaned_up_later(self):
        errors = []

        def request():
            try:
                self.pipe.sender.communicate(_blocking_callback, timeout_in_seconds=5)
            except Exception as error:
                errors.append(error)

        requester = Thread(target=request, daemon=True)
        requester.start()
        try:
            self.assertTrue(_CALLBACK_STARTED.wait(2))
            started = time.monotonic()
            with self.assertRaisesRegex(TimeoutError, "receiver"):
                destroy_app(self.app, timeout_in_seconds=0.3)
            self.assertLess(time.monotonic() - started, 2)
            requester.join(timeout=2)
            self.assertFalse(requester.is_alive())
            self.assertIsInstance(errors[0], CommunicationError)
            self.assertFalse(self.runtime.thread.is_alive())
        finally:
            _CALLBACK_RELEASE.set()
            requester.join(timeout=2)
        destroy_app(self.app)
        self.assertFalse(self.data._receiver_thread.is_alive())

    def test_receiver_cleanup_failure_does_not_skip_middleware_cleanup(self):
        with (
            patch.object(self.data, "destroy", side_effect=RuntimeError("cleanup failed")),
            self.assertRaisesRegex(RuntimeError, "cleanup failed"),
        ):
            destroy_app(self.app)
        self.assertFalse(self.runtime.thread.is_alive())

    def test_cancellation_resistant_task_has_a_bounded_shutdown(self):
        started = Event()
        release = Event()

        async def resistant_task():
            started.set()
            while not release.is_set():
                with suppress(asyncio.CancelledError):
                    await asyncio.sleep(0.01)

        asyncio.run_coroutine_threadsafe(resistant_task(), self.runtime.loop)
        try:
            self.assertTrue(started.wait(2))
            before = time.monotonic()
            with self.assertRaises(TimeoutError):
                destroy_app(self.app, timeout_in_seconds=0.2)
            self.assertLess(time.monotonic() - before, 2)
            self.assertFalse(self.runtime.loop.is_closed())
        finally:
            release.set()
        destroy_app(self.app)
        self.assertFalse(self.runtime.thread.is_alive())

    def test_concurrent_shutdown_calls_are_safe(self):
        with self.app.test_client() as client, client.get("/display", buffered=True) as response:
            self.assertEqual(200, response.status_code)
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda _: destroy_app(self.app), range(12)))
        self.assertFalse(self.runtime.thread.is_alive())
        self.assertFalse(self.data._receiver_thread.is_alive())
        self.assertTrue(all(not worker.is_alive() for worker in self.runtime.executor.workers))

    def test_waiting_for_shutdown_lock_has_a_deadline(self):
        self.runtime.shutdown_lock.acquire()
        try:
            with self.assertRaisesRegex(TimeoutError, "shutdown lock"):
                destroy_app(self.app, timeout_in_seconds=0.05)
        finally:
            self.runtime.shutdown_lock.release()
