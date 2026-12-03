from http import HTTPStatus

from remote_eink.controllers.cycling import AutoCyclingDisplayController
from remote_eink.storage.image.memory import InMemoryImageStore
from test._common import AppTestBase
from test.drivers._common import DummyBaseDisplayDriver


class TestDisplaySettings(AppTestBase):
    def setUp(self):
        super().setUp()
        self.controller = AutoCyclingDisplayController(DummyBaseDisplayDriver(), InMemoryImageStore())
        self.app_data.add_display_controller(self.controller)
        self.url = f"/display/{self.controller.identifier}/settings"

    def tearDown(self):
        self.controller.stop()
        super().tearDown()

    def test_get_and_update_cycling(self):
        self.assertEqual("manual", self.client.get(self.url).json["cycleType"])
        for mode in ("sequential", "random", "manual", "sequential"):
            result = self.client.put(self.url, json={"cycleType": mode, "cycleAfterSeconds": 120})
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(mode, result.json["cycleType"])
            self.assertEqual(mode, self.client.get(self.url).json["cycleType"])
            snapshot = self.client.get(f"/display/{self.controller.identifier}").json
            self.assertEqual(mode != "manual", snapshot["cycleImages"])
            self.assertEqual(mode == "random", snapshot["cycleRandomly"])
            self.assertEqual(120, self.controller.cycle_image_after_seconds)
            jobs = self.controller._scheduler.get_jobs()
            if mode == "manual":
                self.assertFalse(jobs)
            else:
                self.assertEqual(1, len(jobs))
                self.assertEqual(120, jobs[0].trigger.interval.total_seconds())

    def test_reject_invalid_settings_without_mutation(self):
        for payload in (
            {"cycleType": "unknown", "cycleAfterSeconds": 60},
            {"cycleType": "random", "cycleAfterSeconds": 0},
            {"cycleType": "random", "cycleAfterSeconds": 1.5},
            {"cycleType": "random", "cycleAfterSeconds": True},
            {"cycleType": "random"},
            {"cycleType": "random", "cycleAfterSeconds": 60, "extra": 1},
        ):
            self.assertEqual(HTTPStatus.BAD_REQUEST, self.client.put(self.url, json=payload).status_code)
        self.assertFalse(self.controller.cycle_images)

    def test_unsupported_and_missing_display(self):
        url = f"/display/{self.display_controller.identifier}/settings"
        self.assertEqual({"cyclingSupported": False}, self.client.get(url).json)
        payload = {"cycleType": "random", "cycleAfterSeconds": 60}
        self.assertEqual(HTTPStatus.CONFLICT, self.client.put(url, json=payload).status_code)
        self.assertEqual(HTTPStatus.NOT_FOUND, self.client.get("/display/missing/settings").status_code)
