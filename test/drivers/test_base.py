import unittest
from abc import abstractmethod
from threading import Event, Thread
from time import sleep
from typing import override
from unittest.mock import MagicMock

from remote_eink.drivers.base import BaseDisplayDriver, DisplayDriver, ListenableDisplayDriver
from test.drivers._common import DummyBaseDisplayDriver
from test.storage._common import BLACK_IMAGE, WHITE_IMAGE


class AbstractTest:
    class TestDisplayDriver[DisplayDriverType: DisplayDriver](unittest.TestCase):
        """
        Tests for `DisplayDriver`.
        """

        @abstractmethod
        def create_display_driver(self) -> DisplayDriverType:
            """
            Creates a display driver.
            :return: created display driver
            """

        @override
        def setUp(self):
            super().setUp()
            self.display_driver: DisplayDriverType = self.create_display_driver()

        def test_sleep(self):
            self.assertFalse(self.display_driver.sleeping)
            self.display_driver.sleep()
            self.assertTrue(self.display_driver.sleeping)
            self.display_driver.sleep()
            self.assertTrue(self.display_driver.sleeping)

        def test_wake(self):
            self.assertFalse(self.display_driver.sleeping)
            self.display_driver.sleep()
            assert self.display_driver.sleeping
            self.display_driver.wake()
            self.assertFalse(self.display_driver.sleeping)
            self.display_driver.wake()
            self.assertFalse(self.display_driver.sleeping)

        def test_display(self):
            self.display_driver.display(WHITE_IMAGE)
            self.assertEqual(WHITE_IMAGE, self.display_driver.image)
            self.display_driver.display(BLACK_IMAGE)
            self.assertEqual(BLACK_IMAGE, self.display_driver.image)

        def test_display_when_sleeping(self):
            self.display_driver.sleep()
            assert self.display_driver.sleeping
            self.display_driver.display(WHITE_IMAGE)
            self.assertFalse(self.display_driver.sleeping)

        def test_clear(self):
            self.display_driver.display(WHITE_IMAGE)
            assert self.display_driver.image == WHITE_IMAGE
            self.display_driver.clear()
            self.assertIsNone(self.display_driver.image)


class TestBaseDisplayDriver(AbstractTest.TestDisplayDriver[BaseDisplayDriver], unittest.TestCase):
    """
    Tests for `BaseDisplayDriver`.
    """

    @override
    def create_display_driver(self) -> DummyBaseDisplayDriver:
        return DummyBaseDisplayDriver()

    def test_screen_image_is_image_given(self):
        display_driver = DummyBaseDisplayDriver()
        self.assertEqual(WHITE_IMAGE, display_driver.screen_image(WHITE_IMAGE))
        self.assertEqual([], display_driver.operations)

    def test_init_to_sleeping(self):
        display_driver = DummyBaseDisplayDriver(sleeping=True)
        self.assertTrue(display_driver.sleeping)

    def test_init_with_image(self):
        display_driver = DummyBaseDisplayDriver(image=WHITE_IMAGE)
        self.assertEqual(WHITE_IMAGE, display_driver.image)

    def test_clear_calls_hardware_once(self):
        for image in (None, WHITE_IMAGE):
            with self.subTest(image=image):
                display_driver = DummyBaseDisplayDriver(image=image)
                display_driver.operations.clear()
                display_driver.clear()
                self.assertEqual(["clear"], display_driver.operations)
                self.assertIsNone(display_driver.image)

    def test_clear_wakes_before_clearing(self):
        for image in (None, WHITE_IMAGE):
            with self.subTest(image=image):
                display_driver = DummyBaseDisplayDriver(image=image)
                display_driver.sleep()
                display_driver.operations.clear()
                display_driver.clear()
                self.assertEqual(["wake", "clear"], display_driver.operations)
                self.assertFalse(display_driver.sleeping)
                self.assertIsNone(display_driver.image)

    def test_clear_failure_preserves_image(self):
        display_driver = DummyBaseDisplayDriver(image=WHITE_IMAGE)
        display_driver.operations.clear()
        display_driver.clear_error = RuntimeError("Clear failed")
        with self.assertRaisesRegex(RuntimeError, "Clear failed"):
            display_driver.clear()
        self.assertEqual(["clear"], display_driver.operations)
        self.assertEqual(WHITE_IMAGE, display_driver.image)


class TestBaseDisplayDriverThreadSafety(unittest.TestCase):
    def test_one_thread_uses_the_device_at_a_time(self):
        # E.g. the cycling scheduler, an API request and the sleep timer can all use the driver at once.
        in_use = Event()
        overlaps = []

        class SlowDriver(DummyBaseDisplayDriver):
            def _use(self, operation: str):
                if in_use.is_set():
                    overlaps.append(operation)
                in_use.set()
                sleep(0.05)
                in_use.clear()

            @override
            def _display(self, image_data: bytes):
                self._use("display")

            @override
            def _clear(self):
                self._use("clear")

            @override
            def _sleep(self):
                self._use("sleep")

            @override
            def _wake(self):
                self._use("wake")

        driver = SlowDriver()
        threads = [
            Thread(target=lambda: driver.display(WHITE_IMAGE)),
            Thread(target=lambda: driver.display(BLACK_IMAGE)),
            Thread(target=driver.clear),
            Thread(target=driver.sleep),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertEqual([], overlaps)


class TestBaseDisplayDriverDrawing(unittest.TestCase):
    def test_drawing_only_while_the_device_draws_or_clears(self):
        seen = []

        class RecordingDriver(DummyBaseDisplayDriver):
            @override
            def _display(self, image_data: bytes):
                seen.append(("display", self.drawing))

            @override
            def _clear(self):
                seen.append(("clear", self.drawing))

            @override
            def _wake(self):
                seen.append(("wake", self.drawing))

        driver = RecordingDriver(sleeping=True)
        self.assertFalse(driver.drawing)
        driver.display(WHITE_IMAGE)
        self.assertFalse(driver.drawing)
        driver.clear()
        self.assertEqual([("wake", False), ("display", True), ("clear", True)], seen)
        self.assertFalse(driver.drawing)

    def test_not_drawing_after_the_device_fails(self):
        driver = DummyBaseDisplayDriver(image=WHITE_IMAGE)
        driver.clear_error = RuntimeError("Clear failed")
        with self.assertRaises(RuntimeError):
            driver.clear()
        self.assertFalse(driver.drawing)

    def test_drawing_can_be_seen_from_another_thread_while_drawing(self):
        started, finish = Event(), Event()

        class SlowDriver(DummyBaseDisplayDriver):
            @override
            def _display(self, image_data: bytes):
                started.set()
                finish.wait(timeout=10)

        driver = SlowDriver()
        thread = Thread(target=driver.display, args=(WHITE_IMAGE,))
        thread.start()
        self.assertTrue(started.wait(timeout=10))
        self.assertTrue(driver.drawing)
        finish.set()
        thread.join(timeout=10)
        self.assertFalse(driver.drawing)

    def test_listenable_driver_reports_underlying_drawing(self):
        underlying = DummyBaseDisplayDriver()
        underlying._drawing = True
        self.assertTrue(ListenableDisplayDriver(underlying).drawing)


class TestListenableDisplayDriver(AbstractTest.TestDisplayDriver[ListenableDisplayDriver], unittest.TestCase):
    """
    Tests for `ListenableDisplayDriver`.
    """

    @override
    def setUp(self):
        super().setUp()
        self.listener = MagicMock()

    @override
    def create_display_driver(self) -> ListenableDisplayDriver:
        return ListenableDisplayDriver(DummyBaseDisplayDriver())

    def test_screen_image_is_from_underlying_driver(self):
        underlying = DummyBaseDisplayDriver()
        underlying.screen_image = MagicMock(return_value=BLACK_IMAGE)
        self.assertEqual(BLACK_IMAGE, ListenableDisplayDriver(underlying).screen_image(WHITE_IMAGE))
        underlying.screen_image.assert_called_once_with(WHITE_IMAGE)

    def test_listener_display(self):
        self.display_driver.event_listeners.add(self.listener, ListenableDisplayDriver.Event.DISPLAY)
        self.display_driver.display(WHITE_IMAGE)
        self.assertEqual(1, self.listener.call_count)
        self.assertEqual((WHITE_IMAGE,), self.listener.call_args.args)

    def test_listener_clear(self):
        self.display_driver.event_listeners.add(self.listener, ListenableDisplayDriver.Event.CLEAR)
        self.display_driver.clear()
        self.assertEqual(1, self.listener.call_count)
        self.assertEqual((), self.listener.call_args.args)

    def test_listener_sleep(self):
        assert not self.display_driver.sleeping
        self.display_driver.event_listeners.add(self.listener, ListenableDisplayDriver.Event.SLEEP)
        self.display_driver.sleep()
        self.display_driver.sleep()
        self.assertEqual(1, self.listener.call_count)
        self.assertEqual((), self.listener.call_args.args)

    def test_listener_wake(self):
        self.display_driver.sleep()
        self.display_driver.event_listeners.add(self.listener, ListenableDisplayDriver.Event.WAKE)
        self.display_driver.wake()
        self.display_driver.wake()
        self.assertEqual(1, self.listener.call_count)
        self.assertEqual((), self.listener.call_args.args)
