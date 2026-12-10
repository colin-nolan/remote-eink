import time
import unittest
from threading import Event, Thread
from typing import override
from unittest.mock import patch

from remote_eink.controllers.base import SleepyDisplayController
from remote_eink.controllers.simple import SimpleDisplayController
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.storage.image.memory import InMemoryImageStore
from remote_eink.transformers.base import InvalidConfigurationError
from test.drivers._common import DummyBaseDisplayDriver
from test.storage._common import BLACK_IMAGE, WHITE_IMAGE

_SLEEP_AFTER = 0.2
_RECHECK = 0.1


def _wait_until(condition, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class TestSleepyDisplayController(unittest.TestCase):
    @override
    def setUp(self):
        self.device = DummyBaseDisplayDriver()
        self.inner = SimpleDisplayController(
            driver=self.device, image_store=InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE])
        )
        patcher = patch.object(SleepyDisplayController, "RECHECK_SECONDS", _RECHECK)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.controller = SleepyDisplayController(self.inner, sleep_after_seconds=_SLEEP_AFTER)
        self.addCleanup(self.controller.stop)

    def test_sleeps_after_start_even_if_nothing_is_displayed(self):
        self.controller.start()
        self.assertFalse(self.device.sleeping)
        self.assertTrue(_wait_until(lambda: self.device.sleeping))

    def test_sleeps_only_once_idle_after_a_change(self):
        self.controller.start()
        time.sleep(_SLEEP_AFTER * 0.75)
        self.controller.display(WHITE_IMAGE.identifier)
        changed = time.monotonic()
        self.assertTrue(_wait_until(lambda: self.device.sleeping))
        self.assertGreaterEqual(time.monotonic() - changed, _SLEEP_AFTER * 0.9)

    def test_tries_a_failed_sleep_again(self):
        attempts = []

        def sleep_failing_twice():
            attempts.append(time.monotonic())
            if len(attempts) <= 2:
                raise TimeoutError("busy pin stayed on")

        with patch.object(self.device, "_sleep", side_effect=sleep_failing_twice):
            self.controller.start()
            self.assertTrue(_wait_until(lambda: self.device.sleeping))
        self.assertEqual(3, len(attempts))

    def test_puts_back_to_sleep_a_device_woken_without_the_display_changing(self):
        self.controller.start()
        self.assertTrue(_wait_until(lambda: self.device.sleeping))
        # e.g. woken to draw, but the draw failed part way.
        failing = patch.object(self.device, "_display", side_effect=TimeoutError("busy pin stayed on"))
        with failing, self.assertRaises(TimeoutError):
            self.controller.display(WHITE_IMAGE.identifier)
        self.assertFalse(self.device.sleeping)
        self.assertTrue(_wait_until(lambda: self.device.sleeping))

    def test_waking_counts_as_activity(self):
        self.controller.start()
        self.assertTrue(_wait_until(lambda: self.device.sleeping))
        self.controller.driver.wake()
        woken = time.monotonic()
        self.assertTrue(_wait_until(lambda: self.device.sleeping))
        self.assertGreaterEqual(time.monotonic() - woken, _SLEEP_AFTER * 0.9)

    def test_does_not_sleep_while_drawing(self):
        started, finish = Event(), Event()
        operations = []

        def slow_display(image_data):
            started.set()
            finish.wait(timeout=10)
            operations.append("drawn")

        def record_sleep():
            operations.append("sleep")

        with (
            patch.object(self.device, "_display", side_effect=slow_display),
            patch.object(self.device, "_sleep", side_effect=record_sleep),
        ):
            self.controller.start()
            thread = Thread(target=self.controller.display, args=(WHITE_IMAGE.identifier,))
            thread.start()
            self.assertTrue(started.wait(timeout=5))
            time.sleep(_SLEEP_AFTER * 2)
            self.assertEqual([], operations)
            finish.set()
            thread.join(timeout=5)
            self.assertTrue(_wait_until(lambda: self.device.sleeping))
        self.assertEqual(["drawn", "sleep"], operations)

    def test_nothing_is_slept_once_stopped(self):
        self.controller.start()
        self.controller.stop()
        time.sleep(_SLEEP_AFTER * 2)
        self.assertFalse(self.device.sleeping)

    def test_not_started_does_nothing(self):
        self.controller.display(WHITE_IMAGE.identifier)
        time.sleep(_SLEEP_AFTER * 2)
        self.assertFalse(self.device.sleeping)

    def test_configuration_includes_sleep_time(self):
        self.assertEqual({"sleep_after_seconds": _SLEEP_AFTER}, self.controller.configuration)

    def test_shortening_sleep_time_counts_from_last_activity(self):
        self.controller.sleep_after_seconds = 60
        self.controller.start()
        time.sleep(_SLEEP_AFTER)
        self.assertFalse(self.device.sleeping)
        self.controller.modify_configuration({"sleep_after_seconds": _SLEEP_AFTER / 2})
        self.assertEqual(_SLEEP_AFTER / 2, self.controller.sleep_after_seconds)
        # Already idle for longer than the new time.
        self.assertTrue(_wait_until(lambda: self.device.sleeping, timeout=_SLEEP_AFTER / 2))

    def test_lengthening_sleep_time_delays_sleep(self):
        self.controller.start()
        self.controller.sleep_after_seconds = 60
        time.sleep(_SLEEP_AFTER * 2)
        self.assertFalse(self.device.sleeping)

    def test_rejects_invalid_sleep_time_without_change(self):
        for value in (0, -1, 10**100, float("inf"), float("nan"), "60", None, True, {}, []):
            with self.subTest(value=value):
                with self.assertRaises(InvalidConfigurationError):
                    self.controller.modify_configuration({"sleep_after_seconds": value})
                with self.assertRaises(ValueError):
                    self.controller.sleep_after_seconds = value
                self.assertEqual(_SLEEP_AFTER, self.controller.sleep_after_seconds)

    def test_rejects_unknown_settings_without_changing_sleep_time(self):
        with self.assertRaises(InvalidConfigurationError):
            self.controller.modify_configuration({"sleep_after_seconds": 60, "unknown": 1})
        self.assertEqual(_SLEEP_AFTER, self.controller.sleep_after_seconds)

    def test_saved_sleep_time_takes_precedence(self):
        store = InMemoryConfigurationStore()
        first = SleepyDisplayController(self.inner, 30, configuration_store=store)
        first.sleep_after_seconds = 90
        second = SleepyDisplayController(self.inner, 30, configuration_store=store)
        self.assertEqual(90, second.sleep_after_seconds)

    def test_rejects_invalid_constructor_sleep_time(self):
        with self.assertRaises(ValueError):
            SleepyDisplayController(self.inner, 0)


if __name__ == "__main__":
    unittest.main()
