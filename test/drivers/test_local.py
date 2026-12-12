import unittest
from threading import get_ident
from unittest.mock import Mock, patch

from remote_eink.drivers.local import LocalDisplayDriver, _LocalScreenWindow, _run_local_screen_window


class TestLocalScreenWindow(unittest.TestCase):
    def test_requests_are_displayed_on_the_event_loop_thread(self):
        connection = Mock()
        connection.recv.side_effect = [b"image", EOFError]
        screen = _LocalScreenWindow(connection, stop_requested=Mock(is_set=Mock(return_value=False)))
        screen._window = Mock()
        displayed = []
        screen._display = lambda data: displayed.append((get_ident(), data))
        screen._receive_requests()
        self.assertEqual([], displayed)
        screen._handle_display_requests()
        self.assertEqual([(get_ident(), b"image")], displayed)
        self.assertIsNone(screen._window)

    def test_shutdown_event_stops_window_without_waiting_for_pipe(self):
        screen = _LocalScreenWindow(Mock(), stop_requested=Mock(is_set=Mock(return_value=True)))
        window = screen._window = Mock()
        screen._handle_display_requests()
        window.destroy.assert_called_once()
        screen._communication_pipe.recv.assert_not_called()

    def test_close_button_destroys_window(self):
        screen = _LocalScreenWindow(Mock(), stop_requested=Mock())
        window = Mock()
        with patch.object(screen, "_create_window", return_value=window), patch("remote_eink.drivers.local.Thread"):
            screen.run()
        name, close = window.protocol.call_args.args
        self.assertEqual("WM_DELETE_WINDOW", name)
        close()
        screen.stop()
        window.destroy.assert_called_once()

    def test_keyboard_interrupt_closes_window_and_connection(self):
        connection = Mock()
        with patch("remote_eink.drivers.local._LocalScreenWindow") as window_type:
            window = window_type.return_value
            window.run.side_effect = KeyboardInterrupt
            _run_local_screen_window(connection, Mock())
        window.stop.assert_called_once()
        connection.close.assert_called_once()


class TestLocalDisplayShutdown(unittest.TestCase):
    def test_wait_until_closed_reports_process_exit(self):
        driver = LocalDisplayDriver()
        process = driver._window_process = Mock()
        process.is_alive.side_effect = [True, False]
        self.assertFalse(driver.wait_until_closed(timeout=0.2))
        self.assertTrue(driver.wait_until_closed(timeout=0.2))
        self.assertEqual(2, process.join.call_count)
        process.join.assert_called_with(timeout=0.2)

    def test_stop_does_not_write_to_image_pipe_and_can_be_repeated(self):
        driver = LocalDisplayDriver()
        process = driver._window_process = Mock(is_alive=Mock(return_value=False))
        connection = driver._connection = Mock()
        driver.stop()
        driver.stop()
        connection.send.assert_not_called()
        connection.close.assert_called_once()
        self.assertIsNone(driver._connection)
        self.assertTrue(driver._stop_requested.is_set())
        process.join.assert_called_once_with(timeout=5)
        process.close.assert_called_once()

    def test_unresponsive_window_is_terminated(self):
        driver = LocalDisplayDriver()
        process = driver._window_process = Mock()
        process.is_alive.side_effect = [True, False, False]
        driver.stop()
        process.terminate.assert_called_once()
        process.close.assert_called_once()
        self.assertIsNone(driver._window_process)


class TestLocalDisplayWindowClosed(unittest.TestCase):
    def test_display_fails_rather_than_blocks_once_window_has_gone(self):
        driver = LocalDisplayDriver()
        with patch("remote_eink.drivers.local.Process") as process_type:
            process_type.return_value.is_alive.return_value = True
            driver.start()
            try:
                # More than a pipe holds, which would block if anything else kept the window's end open.
                with self.assertRaises(BrokenPipeError):
                    driver._display(b"x" * (4 * 1024 * 1024))
            finally:
                process_type.return_value.is_alive.return_value = False
                driver.stop()

    def test_closed_window_is_opened_again_to_display(self):
        driver = LocalDisplayDriver()
        with patch("remote_eink.drivers.local.Process") as process_type:
            closed_window, window = Mock(), Mock()
            closed_window.is_alive.return_value = False
            window.is_alive.return_value = True
            process_type.side_effect = [closed_window, window]
            driver.start()
            first_connection = driver._connection
            assert first_connection is not None
            with patch("remote_eink.drivers.local.Pipe", return_value=(Mock(), Mock())) as pipe:
                driver._display(b"image")
                (connection, _) = pipe.return_value
            closed_window.close.assert_called_once()
            self.assertTrue(first_connection.closed)
            window.start.assert_called_once()
            connection.send.assert_called_once_with(b"image")
            window.is_alive.return_value = False
            driver.stop()

    def test_display_before_start_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "not started"):
            LocalDisplayDriver()._display(b"image")
