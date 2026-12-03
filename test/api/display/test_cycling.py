from http import HTTPStatus

from remote_eink.controllers.cycling import AutoCyclingDisplayController
from remote_eink.storage.image.memory import InMemoryImageStore
from test._common import AppTestBase
from test.drivers._common import DummyBaseDisplayDriver


class TestDisplayCycling(AppTestBase):
    def setUp(self):
        super().setUp()
        self.controller = AutoCyclingDisplayController(DummyBaseDisplayDriver(), InMemoryImageStore())
        self.app_data.add_display_controller(self.controller)
        self.url = f"/display/{self.controller.identifier}"

    def tearDown(self):
        self.controller.stop()
        super().tearDown()

    def test_get_default_properties(self):
        for property_name, expected in (
            ("cycle-images", False),
            ("cycle-randomly", False),
            ("cycle-after-seconds", 3600),
        ):
            with self.subTest(property_name=property_name):
                result = self.client.get(f"{self.url}/{property_name}")
                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertEqual(expected, result.json)

    def test_set_properties_independently_while_disabled(self):
        for property_name, value in (("cycle-randomly", True), ("cycle-after-seconds", 120)):
            result = self.client.put(f"{self.url}/{property_name}", json=value)
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(value, result.json)
            self.assertEqual(value, self.client.get(f"{self.url}/{property_name}").json)
            self.assertFalse(self.controller.cycle_images)
            self.assertFalse(self.controller._scheduler.get_jobs())
        self.assertTrue(self.controller.cycle_images_randomly)
        self.assertEqual(120, self.controller.cycle_image_after_seconds)

        for enabled in (True, False, True):
            result = self.client.put(f"{self.url}/cycle-images", json=enabled)
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(enabled, result.json)
            self.assertEqual(enabled, self.client.get(f"{self.url}/cycle-images").json)
            snapshot = self.client.get(self.url).json
            self.assertEqual(enabled, snapshot["cycleImages"])
            self.assertTrue(snapshot["cycleRandomly"])
            self.assertEqual(120, snapshot["cycleAfterSeconds"])
            jobs = self.controller._scheduler.get_jobs()
            self.assertEqual(int(enabled), len(jobs))
            if enabled:
                self.assertEqual(120, jobs[0].trigger.interval.total_seconds())

    def test_update_interval_while_cycling_preserves_random_order(self):
        self.controller.cycle_images_randomly = True
        self.controller.cycle_images = True
        for seconds in (120, 30, 300):
            with self.subTest(seconds=seconds):
                result = self.client.put(f"{self.url}/cycle-after-seconds", json=seconds)
                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertEqual(seconds, result.json)
                self.assertEqual(seconds, self.client.get(f"{self.url}/cycle-after-seconds").json)
                self.assertTrue(self.controller.cycle_images)
                self.assertTrue(self.controller.cycle_images_randomly)
                jobs = self.controller._scheduler.get_jobs()
                self.assertEqual(1, len(jobs))
                self.assertEqual(seconds, jobs[0].trigger.interval.total_seconds())

    def test_update_random_order_preserves_interval_and_countdown(self):
        self.controller.cycle_image_after_seconds = 120
        self.controller.cycle_images = True
        job = self.controller._scheduler.get_jobs()[0]
        next_run_time = job.next_run_time
        for randomly in (True, False):
            result = self.client.put(f"{self.url}/cycle-randomly", json=randomly)
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(randomly, result.json)
            self.assertEqual(randomly, self.client.get(f"{self.url}/cycle-randomly").json)
            self.assertTrue(self.controller.cycle_images)
            self.assertEqual(120, self.controller.cycle_image_after_seconds)
            self.assertEqual([job], self.controller._scheduler.get_jobs())
            self.assertEqual(next_run_time, job.next_run_time)

    def test_reject_invalid_properties_without_mutation(self):
        self.controller.cycle_image_after_seconds = 120
        self.controller.cycle_images_randomly = True
        self.controller.cycle_images = True
        job = self.controller._scheduler.get_jobs()[0]
        next_run_time = job.next_run_time
        invalid_values = {
            "cycle-images": (0, 1, "true", None, {}, []),
            "cycle-randomly": (0, 1, "true", None, {}, []),
            "cycle-after-seconds": (0, -1, 10**100, "60", None, 1.5, True, {}, []),
        }
        for property_name, values in invalid_values.items():
            for value in values:
                with self.subTest(property_name=property_name, value=value):
                    result = self.client.put(f"{self.url}/{property_name}", json=value)
                    self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
                    self.assertTrue(self.controller.cycle_images)
                    self.assertTrue(self.controller.cycle_images_randomly)
                    self.assertEqual(120, self.controller.cycle_image_after_seconds)
                    self.assertEqual([job], self.controller._scheduler.get_jobs())
                    self.assertEqual(next_run_time, job.next_run_time)

    def test_unsupported_and_missing_display(self):
        for property_name, value in (("cycle-images", True), ("cycle-randomly", True), ("cycle-after-seconds", 60)):
            with self.subTest(property_name=property_name):
                url = f"/display/{self.display_controller.identifier}/{property_name}"
                self.assertEqual(HTTPStatus.CONFLICT, self.client.get(url).status_code)
                self.assertEqual(HTTPStatus.CONFLICT, self.client.put(url, json=value).status_code)
                missing = f"/display/missing/{property_name}"
                self.assertEqual(HTTPStatus.NOT_FOUND, self.client.get(missing).status_code)
                self.assertEqual(HTTPStatus.NOT_FOUND, self.client.put(missing, json=value).status_code)
