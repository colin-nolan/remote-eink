from http import HTTPStatus

from remote_eink.controllers.base import SleepyDisplayController
from remote_eink.controllers.cycling import AutoCyclingDisplayController
from remote_eink.storage.image.memory import InMemoryImageStore
from test._common import AppTestBase
from test.drivers._common import DummyBaseDisplayDriver


class TestControllerConfigurationWithoutSettings(AppTestBase):
    """
    Tests for the `/display/{displayId}/controller/configuration` endpoint with a controller that has no settings.
    """

    def setUp(self):
        super().setUp()
        self.url = f"/display/{self.display_controller.identifier}/controller/configuration"

    def test_get(self):
        result = self.client.get(self.url)
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual({}, result.json)

    def test_patch_empty(self):
        result = self.client.patch(self.url, json={})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual({}, result.json)

    def test_patch_unknown_setting(self):
        result = self.client.patch(self.url, json={"unknown": 1})
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
        self.assertIn("unknown", result.json["detail"])
        self.assertEqual({}, self.client.get(self.url).json)

    def test_patch_non_object(self):
        for body in ([], True, 1, "text"):
            with self.subTest(body=body):
                self.assertEqual(HTTPStatus.BAD_REQUEST, self.client.patch(self.url, json=body).status_code)

    def test_missing_display(self):
        url = "/display/missing/controller/configuration"
        self.assertEqual(HTTPStatus.NOT_FOUND, self.client.get(url).status_code)
        self.assertEqual(HTTPStatus.NOT_FOUND, self.client.patch(url, json={}).status_code)

    def test_display_has_no_cycling_properties(self):
        result = self.client.get(f"/display/{self.display_controller.identifier}")
        for property_name in ("cycleImages", "cycleRandomly", "cycleAfterSeconds"):
            self.assertNotIn(property_name, result.json)


class TestControllerConfigurationWithCycling(AppTestBase):
    """
    Tests for the `/display/{displayId}/controller/configuration` endpoint with an auto cycling controller.
    """

    def setUp(self):
        super().setUp()
        self.controller = AutoCyclingDisplayController(DummyBaseDisplayDriver(), InMemoryImageStore())
        self.app_data.add_display_controller(self.controller)
        self.url = f"/display/{self.controller.identifier}/controller/configuration"

    def tearDown(self):
        self.controller.stop()
        super().tearDown()

    def test_get_defaults(self):
        result = self.client.get(self.url)
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(
            {"cycle_images": False, "cycle_images_randomly": False, "cycle_image_after_seconds": 3600}, result.json
        )

    def test_patch_empty_changes_nothing(self):
        before = self.client.get(self.url).json
        result = self.client.patch(self.url, json={})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(before, result.json)

    def test_set_properties_independently_while_disabled(self):
        for name, value in (("cycle_images_randomly", True), ("cycle_image_after_seconds", 120)):
            result = self.client.patch(self.url, json={name: value})
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(value, result.json[name])
            self.assertEqual(result.json, self.client.get(self.url).json)
            self.assertFalse(self.controller.cycle_images)
            self.assertFalse(self.controller._scheduler.get_jobs())
        self.assertTrue(self.controller.cycle_images_randomly)
        self.assertEqual(120, self.controller.cycle_image_after_seconds)

        for enabled in (True, False, True):
            result = self.client.patch(self.url, json={"cycle_images": enabled})
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(
                {"cycle_images": enabled, "cycle_images_randomly": True, "cycle_image_after_seconds": 120},
                result.json,
            )
            jobs = self.controller._scheduler.get_jobs()
            self.assertEqual(int(enabled), len(jobs))
            if enabled:
                self.assertEqual(120, jobs[0].trigger.interval.total_seconds())

    def test_update_interval_while_cycling_preserves_other_settings(self):
        self.controller.cycle_images_randomly = True
        self.controller.cycle_images = True
        for seconds in (120, 30, 300, 1.5):
            with self.subTest(seconds=seconds):
                result = self.client.patch(self.url, json={"cycle_image_after_seconds": seconds})
                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertEqual(seconds, result.json["cycle_image_after_seconds"])
                self.assertTrue(self.controller.cycle_images)
                self.assertTrue(self.controller.cycle_images_randomly)
                jobs = self.controller._scheduler.get_jobs()
                self.assertEqual(1, len(jobs))
                self.assertEqual(seconds, jobs[0].trigger.interval.total_seconds())

    def test_update_random_order_preserves_countdown(self):
        self.controller.cycle_image_after_seconds = 120
        self.controller.cycle_images = True
        job = self.controller._scheduler.get_jobs()[0]
        next_run_time = job.next_run_time
        for randomly in (True, False):
            result = self.client.patch(self.url, json={"cycle_images_randomly": randomly})
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(randomly, result.json["cycle_images_randomly"])
            self.assertEqual([job], self.controller._scheduler.get_jobs())
            self.assertEqual(next_run_time, job.next_run_time)

    def test_update_multiple_settings(self):
        result = self.client.patch(
            self.url, json={"cycle_images": True, "cycle_images_randomly": True, "cycle_image_after_seconds": 120}
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(
            {"cycle_images": True, "cycle_images_randomly": True, "cycle_image_after_seconds": 120}, result.json
        )
        self.assertEqual(120, self.controller._scheduler.get_jobs()[0].trigger.interval.total_seconds())

    def test_reject_invalid_values_without_mutation(self):
        self.controller.cycle_image_after_seconds = 120
        self.controller.cycle_images_randomly = True
        self.controller.cycle_images = True
        job = self.controller._scheduler.get_jobs()[0]
        next_run_time = job.next_run_time
        invalid_values = {
            "cycle_images": (0, 1, "true", None, {}, []),
            "cycle_images_randomly": (0, 1, "true", None, {}, []),
            "cycle_image_after_seconds": (0, -1, 10**100, "60", None, True, {}, []),
            "unknown": (1,),
        }
        for name, values in invalid_values.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    result = self.client.patch(self.url, json={name: value})
                    self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
                    self.assertTrue(self.controller.cycle_images)
                    self.assertTrue(self.controller.cycle_images_randomly)
                    self.assertEqual(120, self.controller.cycle_image_after_seconds)
                    self.assertEqual([job], self.controller._scheduler.get_jobs())
                    self.assertEqual(next_run_time, job.next_run_time)

    def test_invalid_update_changes_none_of_the_settings(self):
        self.controller.cycle_images_randomly = True
        self.controller.cycle_images = True
        before = dict(self.controller.configuration_store)
        for body in (
            {"cycle_images": False, "cycle_images_randomly": False, "cycle_image_after_seconds": 10**100},
            {"cycle_images": False, "cycle_images_randomly": False, "unknown": 1},
        ):
            with self.subTest(body=body):
                self.assertEqual(HTTPStatus.BAD_REQUEST, self.client.patch(self.url, json=body).status_code)
                self.assertTrue(self.controller.cycle_images)
                self.assertEqual(before, dict(self.controller.configuration_store))

    def test_sleepy_controller_exposes_wrapped_configuration(self):
        inner = AutoCyclingDisplayController(DummyBaseDisplayDriver(), InMemoryImageStore())
        self.addCleanup(inner.stop)
        sleepy = SleepyDisplayController(inner)
        self.app_data.add_display_controller(sleepy)
        url = f"/display/{sleepy.identifier}/controller/configuration"
        result = self.client.patch(url, json={"cycle_image_after_seconds": 90})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(90, self.client.get(url).json["cycle_image_after_seconds"])
        self.assertEqual(90, inner.cycle_image_after_seconds)

    def test_sleepy_controller_sleep_time(self):
        inner = AutoCyclingDisplayController(DummyBaseDisplayDriver(), InMemoryImageStore())
        self.addCleanup(inner.stop)
        sleepy = SleepyDisplayController(inner, 300)
        self.app_data.add_display_controller(sleepy)
        url = f"/display/{sleepy.identifier}/controller/configuration"
        self.assertEqual(300, self.client.get(url).json["sleep_after_seconds"])

        result = self.client.patch(url, json={"sleep_after_seconds": 60, "cycle_image_after_seconds": 90})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(60, result.json["sleep_after_seconds"])
        self.assertEqual(90, result.json["cycle_image_after_seconds"])
        self.assertEqual(60, sleepy.sleep_after_seconds)

        for body in ({"sleep_after_seconds": 0}, {"sleep_after_seconds": 30, "cycle_image_after_seconds": 0}):
            with self.subTest(body=body):
                self.assertEqual(HTTPStatus.BAD_REQUEST, self.client.patch(url, json=body).status_code)
                self.assertEqual(60, sleepy.sleep_after_seconds)
                self.assertEqual(90, inner.cycle_image_after_seconds)
