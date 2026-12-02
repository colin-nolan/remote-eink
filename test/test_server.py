import socket
import time
import unittest
from threading import Event, Semaphore, Thread
from typing import override
from unittest.mock import MagicMock, patch

try:
    import requests
    from get_port import find_free_port

    from remote_eink.server import start

    WEBSERVER_INSTALLED = False
except ImportError:
    WEBSERVER_INSTALLED = True

from remote_eink.app import create_app, get_app_data
from test._common import AppTestBase, create_dummy_display_controller, run_in_different_process

# Note: `get-port` is hard-coded to use this interface
_TEST_INTERFACE = "0.0.0.0"


@unittest.skipIf(WEBSERVER_INSTALLED, "Optional `webserver` not installed")
class TestRun(AppTestBase):
    """
    Test for `run`.
    """

    @override
    def setUp(self):
        self.port, _ = find_free_port()

    def test_start(self):
        controllers = [create_dummy_display_controller()]
        app = create_app(controllers)
        server = start(app, interface=_TEST_INTERFACE, port=self.port)
        try:
            response = requests.get(f"{server.url}/display", timeout=30)
            self.assertEqual(200, response.status_code)
            self.assertEqual([{"id": controller.identifier} for controller in controllers], response.json())
        finally:
            server.stop()

    def test_stop_server(self):
        for i in range(3):
            app = create_app([])
            # Asserting must have stopped on second+ run as using same port
            server = start(app, interface=_TEST_INTERFACE, port=self.port)
            try:
                response = requests.get(f"{server.url}/display", timeout=30)
                self.assertEqual(200, response.status_code)
            finally:
                server.stop()

    def test_change_display_controllers_after_server_started(self):
        app = create_app([])
        server = start(app, interface=_TEST_INTERFACE, port=self.port)
        try:
            response = run_in_different_process(requests.get, f"{server.url}/display", timeout=30)
            self.assertEqual(200, response.status_code)
            self.assertEqual([], response.json())

            display_controller = create_dummy_display_controller()
            get_app_data(app).add_display_controller(display_controller)
            response = run_in_different_process(requests.get, f"{server.url}/display", timeout=30)
            self.assertEqual([{"id": display_controller.identifier}], response.json())
        finally:
            server.stop()

    def test_simultaneous_requests(self):
        display_controller = create_dummy_display_controller()
        app = create_app([display_controller])
        server = start(app, interface=_TEST_INTERFACE, port=self.port)
        exceptions: list[Exception | None] = []
        completed_semaphore = Semaphore(0)

        def do_request():
            try:
                response = run_in_different_process(requests.get, f"{server.url}/display", timeout=15)
                self.assertEqual([{"id": display_controller.identifier}], response.json())
            except Exception as e:
                exceptions.append(e)
            finally:
                completed_semaphore.release()

        number_of_requests = 10
        try:
            for i in range(number_of_requests):
                Thread(target=do_request).start()
            for i in range(number_of_requests):
                completed_semaphore.acquire()
            for exception in exceptions:
                raise exception
            pass
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(WEBSERVER_INSTALLED, "Optional `webserver` not installed")
class TestServerFailures(unittest.TestCase):
    def test_readiness_retries_read_timeouts(self):
        from remote_eink.server import _wait_until_responds

        response = MagicMock()
        response.__enter__.return_value.status_code = 404
        with (
            patch(
                "remote_eink.server.requests.head", side_effect=[requests.exceptions.ReadTimeout(), response]
            ) as head,
            patch("remote_eink.server.time.sleep"),
        ):
            _wait_until_responds("127.0.0.1", 12345, timeout_in_seconds=1)
        self.assertEqual(2, head.call_count)
        response.__exit__.assert_called_once()

    def test_readiness_deadline_is_bounded(self):
        from remote_eink.server import _wait_until_responds

        before = time.monotonic()
        with (
            patch("remote_eink.server.requests.head", side_effect=requests.exceptions.ReadTimeout()),
            self.assertRaises(TimeoutError),
        ):
            _wait_until_responds("127.0.0.1", 12345, timeout_in_seconds=0.05)
        self.assertLess(time.monotonic() - before, 1)

    def test_constructor_failure_reaches_caller_and_cleans_up_app(self):
        from remote_eink.app import APP_ID_PROPERTY
        from remote_eink.app_data import apps_data

        app = create_app([])
        runtime = app.extensions["remote_eink_runtime"]
        before = time.monotonic()
        with (
            patch("remote_eink.server._WSGIServer", side_effect=OSError("cannot create server")),
            self.assertRaisesRegex(RuntimeError, "failed to start") as raised,
        ):
            start(app, interface="127.0.0.1", port=0, timeout_in_seconds=0.5)
        self.assertIsInstance(raised.exception.__cause__, OSError)
        self.assertLess(time.monotonic() - before, 2)
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)
        self.assertFalse(runtime.thread.is_alive())

    def test_bind_failure_cleans_up_app(self):
        from remote_eink.app import APP_ID_PROPERTY
        from remote_eink.app_data import apps_data

        app = create_app([])
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen(1)
            with self.assertRaisesRegex(RuntimeError, "failed to start"):
                start(app, interface="127.0.0.1", port=occupied.getsockname()[1], timeout_in_seconds=1)
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)

    def test_readiness_failure_stops_prepared_server(self):
        from remote_eink.app import APP_ID_PROPERTY
        from remote_eink.app_data import apps_data

        app = create_app([])
        runtime = app.extensions["remote_eink_runtime"]
        with (
            patch("remote_eink.server._wait_until_responds", side_effect=TimeoutError("not ready")),
            self.assertRaisesRegex(TimeoutError, "not ready"),
        ):
            start(app, interface="127.0.0.1", port=0)
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)
        self.assertFalse(runtime.thread.is_alive())

    def test_blocked_http_shutdown_raises_instead_of_hanging_and_can_be_retried(self):
        from remote_eink.server import Server

        app = create_app([])
        server = Server(app, "127.0.0.1", 0)
        release = Event()
        server.server = MagicMock()
        server.server.stop.side_effect = lambda: release.wait(5)
        before = time.monotonic()
        try:
            with self.assertRaises(TimeoutError):
                server.stop(timeout_in_seconds=0.3)
            self.assertLess(time.monotonic() - before, 2)
        finally:
            release.set()
            server.stop(timeout_in_seconds=2)
        self.assertFalse(server._stop_thread.is_alive())

    def test_stop_is_idempotent(self):
        app = create_app([])
        server = start(app, interface="127.0.0.1", port=0)
        self.assertGreater(server.port, 0)
        server.stop(timeout_in_seconds=2)
        server.stop(timeout_in_seconds=2)
        self.assertFalse(server.thread.is_alive())
        self.assertFalse(server._stop_thread.is_alive())

    def test_failed_bind_explicitly_closes_socket(self):
        from remote_eink.server import _WSGIServer

        connection = MagicMock()
        connection.bind.side_effect = OSError("address in use")
        with self.assertRaises(OSError):
            _WSGIServer.bind_socket(connection, ("127.0.0.1", 12345))
        connection.close.assert_called_once()

    def test_blocking_run_cleans_up_after_serve_failure(self):
        from remote_eink.app import APP_ID_PROPERTY
        from remote_eink.app_data import apps_data
        from remote_eink.server import run

        app = create_app([])
        with (
            patch("remote_eink.server._WSGIServer") as factory,
            self.assertRaisesRegex(RuntimeError, "serve failed"),
        ):
            factory.return_value.serve.side_effect = RuntimeError("serve failed")
            run(app, interface="127.0.0.1", port=0)
        factory.return_value.stop.assert_called_once()
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)

    def test_failed_http_stop_can_be_retried(self):
        from remote_eink.server import Server

        server = Server(create_app([]), "127.0.0.1", 0)
        server.server = MagicMock()
        server.server.stop.side_effect = [OSError("stop failed"), None]
        try:
            with self.assertRaisesRegex(OSError, "stop failed"):
                server.stop(timeout_in_seconds=2)
        finally:
            server.stop(timeout_in_seconds=2)
        self.assertEqual(2, server.server.stop.call_count)
