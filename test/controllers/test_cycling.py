import unittest
from threading import Semaphore
from time import monotonic, sleep
from typing import override
from unittest.mock import patch

from remote_eink.controllers.cycling import AutoCyclingDisplayController, CyclableDisplayController
from remote_eink.drivers.base import ListenableDisplayDriver
from remote_eink.images import Image
from remote_eink.storage.image.base import ImageStore
from remote_eink.storage.image.memory import InMemoryImageStore
from test.controllers._common import AbstractTest
from test.drivers._common import DummyBaseDisplayDriver
from test.storage._common import BLACK_IMAGE, WHITE_IMAGE


class TestCyclableDisplayController(AbstractTest.TestDisplayController[CyclableDisplayController]):
    """
    Tests for `CyclableDisplayController`.
    """

    @override
    def create_display_controller(
        self, image_store: ImageStore | None = None, *args, **kwargs
    ) -> CyclableDisplayController:
        return CyclableDisplayController(
            DummyBaseDisplayDriver(), image_store if image_store is not None else InMemoryImageStore()
        )

    def test_display_next_image_when_no_images(self):
        self.assertIsNone(self.display_controller.display_next_image())
        self.assertIsNone(self.display_controller.current_image)
        self.assertIsNone(self.display_controller.display_next_image())
        self.assertIsNone(self.display_controller.current_image)

    def test_display_next_image_when_single_image(self):
        image_store = InMemoryImageStore([WHITE_IMAGE])
        display_controller = self.create_display_controller(image_store)
        self.assertEqual(WHITE_IMAGE, display_controller.display_next_image())
        self.assertEqual(WHITE_IMAGE, display_controller.current_image)
        self.assertEqual(WHITE_IMAGE, display_controller.display_next_image())
        self.assertEqual(WHITE_IMAGE, display_controller.current_image)

    def test_display_next_image_when_multiple_image(self):
        image_store = InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE])
        display_controller = self.create_display_controller(image_store)
        first_image = display_controller.display_next_image()
        second_image = display_controller.display_next_image()
        self.assertCountEqual((WHITE_IMAGE, BLACK_IMAGE), (first_image, second_image))
        self.assertNotEqual(first_image, second_image)

    def test_display_next_image_when_image_removed_and_no_left(self):
        image_store = InMemoryImageStore([WHITE_IMAGE])
        display_controller = self.create_display_controller(image_store)
        self.assertEqual(WHITE_IMAGE, display_controller.display_next_image())
        self.assertEqual(WHITE_IMAGE, display_controller.current_image)
        display_controller.image_store.remove(WHITE_IMAGE.identifier)
        self.assertIsNone(display_controller.current_image)

    def test_display_next_image_when_image_removed_and_some_left(self):
        image_store = InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE])
        display_controller = self.create_display_controller(image_store)
        first_image = display_controller.display_next_image()
        display_controller.image_store.remove(first_image.identifier)
        self.assertIsNotNone(display_controller.current_image)
        self.assertNotEqual(first_image, display_controller.current_image)

    def test_display_next_image_when_image_added(self):
        image_store = InMemoryImageStore([WHITE_IMAGE])
        display_controller = self.create_display_controller(image_store)
        display_controller.display_next_image()
        display_controller.image_store.add(BLACK_IMAGE)
        display_controller.display_next_image()
        self.assertEqual(BLACK_IMAGE, display_controller.current_image)


class TestAutoCyclingDisplayController(AbstractTest.TestDisplayController[AutoCyclingDisplayController]):
    """
    Test for `AutoCyclingDisplayController`.
    """

    @override
    def setUp(self):
        self._display_controllers = []
        super().setUp()

    @override
    def tearDown(self):
        for display_controller in self._display_controllers:
            display_controller.stop()
        super().tearDown()

    @override
    def create_display_controller(
        self, image_store: ImageStore | None = None, **kwargs
    ) -> AutoCyclingDisplayController:
        display_controller = AutoCyclingDisplayController(
            DummyBaseDisplayDriver(),
            image_store if image_store is not None else InMemoryImageStore(),
            cycle_image_after_seconds=0.001,
            **kwargs,
        )
        self._display_controllers.append(display_controller)
        return display_controller

    def test_start(self):
        # FIXME: work out why image transformers are still being applied
        display_controller = self.create_display_controller(
            InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE]), image_transformers=()
        )
        images = list()
        call_semaphore = Semaphore(0)

        def listener(image: Image):
            nonlocal call_semaphore
            nonlocal images
            call_semaphore.release()
            images.append(image)

        display_controller.driver.event_listeners.add_listener(listener, ListenableDisplayDriver.Event.DISPLAY)
        display_controller.start()
        for _ in range(10):
            self.assertTrue(call_semaphore.acquire(timeout=10))
        display_controller.stop()

        self.assertIn(WHITE_IMAGE, images)
        self.assertIn(BLACK_IMAGE, images)

    def test_stop(self):
        display_controller = self.create_display_controller(InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE]))
        changes = 0

        def listener(image: Image):
            nonlocal changes
            changes += 1

        display_controller.driver.event_listeners.add_listener(listener, ListenableDisplayDriver.Event.DISPLAY)
        display_controller.start()
        display_controller.stop()
        end_changes = changes
        sleep(display_controller.cycle_image_after_seconds * 25)
        self.assertEqual(end_changes, changes)

    def test_slow_display_is_shown_for_whole_interval_without_skipping(self):
        # E-paper refreshes can take longer than the interval. The next change should then come an interval after the
        # last one finished, rather than the scheduler skipping runs that are due while a change is in progress.
        interval, refresh = 0.1, 0.3
        refreshes: list[tuple[float, float]] = []

        class SlowDriver(DummyBaseDisplayDriver):
            @override
            def _display(self, image_data: bytes):
                started = monotonic()
                sleep(refresh)
                refreshes.append((started, monotonic()))

        controller = AutoCyclingDisplayController(
            SlowDriver(), InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE]), cycle_image_after_seconds=interval
        )
        self._display_controllers.append(controller)

        with self.assertNoLogs("apscheduler", level="WARNING"):
            controller.start()
            sleep(4 * (interval + refresh))
            controller.stop()

        self.assertGreaterEqual(len(refreshes), 2)
        for (_, finished), (next_started, _) in zip(refreshes, refreshes[1:], strict=False):
            self.assertGreaterEqual(next_started - finished, interval * 0.9)

    def test_start_after_stop(self):
        controller = self.display_controller
        controller.cycle_image_after_seconds = 120
        controller.start()
        controller.stop()
        self.assertFalse(controller.cycle_images)
        controller.start()
        controller.start()
        self.assertTrue(controller.cycle_images)
        self.assertEqual(1, len(controller._scheduler.get_jobs()))

    def test_interval_rejects_invalid_values_before_mutation(self):
        controller = self.display_controller
        controller.cycle_image_after_seconds = 120
        controller.cycle_images = True
        job = controller._scheduler.get_jobs()[0]
        for seconds in (0, -1, True, "60", None, float("nan"), float("inf"), 10**100):
            with self.subTest(seconds=seconds), self.assertRaises(ValueError):
                controller.cycle_image_after_seconds = seconds
            self.assertTrue(controller.cycle_images)
            self.assertFalse(controller.cycle_images_randomly)
            self.assertEqual(120, controller.cycle_image_after_seconds)
            self.assertEqual([job], controller._scheduler.get_jobs())

    def test_boolean_properties_reject_invalid_values(self):
        controller = self.display_controller
        for name in ("cycle_images", "cycle_images_randomly"):
            for value in (0, 1, "true", None):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    setattr(controller, name, value)
                self.assertFalse(controller.cycle_images)
                self.assertFalse(controller.cycle_images_randomly)

    def test_interval_supports_fractional_seconds(self):
        controller = self.display_controller
        controller.cycle_image_after_seconds = 1.5
        self.assertFalse(controller.cycle_images)
        controller.cycle_images = True
        self.assertEqual(1.5, controller._scheduler.get_jobs()[0].trigger.interval.total_seconds())

    def test_random_cycling_uses_available_images_without_repeating_current_image(self):
        controller = self.create_display_controller(InMemoryImageStore([WHITE_IMAGE, BLACK_IMAGE]))
        controller.display(WHITE_IMAGE.identifier)
        controller.cycle_image_after_seconds = 120
        controller.cycle_images_randomly = True
        controller.cycle_images = True
        with patch("remote_eink.controllers.cycling.random.choice", return_value=BLACK_IMAGE) as choose:
            self.assertEqual(BLACK_IMAGE, controller.display_next_image())
        choose.assert_called_once_with([BLACK_IMAGE])
        self.assertEqual(BLACK_IMAGE, controller.current_image)
        controller.image_store.remove(WHITE_IMAGE.identifier)
        self.assertEqual(BLACK_IMAGE, controller.display_next_image())
        controller.image_store.remove(BLACK_IMAGE.identifier)
        self.assertIsNone(controller.display_next_image())
        self.assertIsNone(controller.current_image)


# TODO: test `SleepyDisplayController`


if __name__ == "__main__":
    unittest.main()
