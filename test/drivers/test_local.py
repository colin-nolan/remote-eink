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
        try:
            self.assertFalse(driver.wait_until_closed(timeout=0.2))
            self.assertTrue(driver.wait_until_closed(timeout=0.2))
            self.assertEqual(2, process.join.call_count)
            process.join.assert_called_with(timeout=0.2)
        finally:
            driver._parent_connection.close()
            driver._child_connection.close()

    def test_stop_does_not_write_to_image_pipe_and_can_be_repeated(self):
        driver = LocalDisplayDriver()
        process = driver._window_process = Mock(is_alive=Mock(return_value=False))
        try:
            with patch.object(driver, "_parent_connection") as connection:
                driver.stop()
                driver.stop()
                connection.send.assert_not_called()
            self.assertTrue(driver._stop_requested.is_set())
            process.join.assert_called_once_with(timeout=5)
            process.close.assert_called_once()
        finally:
            driver._parent_connection.close()
            driver._child_connection.close()

    def test_unresponsive_window_is_terminated(self):
        driver = LocalDisplayDriver()
        process = driver._window_process = Mock()
        process.is_alive.side_effect = [True, False, False]
        try:
            driver.stop()
            process.terminate.assert_called_once()
            process.close.assert_called_once()
            self.assertIsNone(driver._window_process)
        finally:
            driver._parent_connection.close()
            driver._child_connection.close()
