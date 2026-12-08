import tempfile
from http import HTTPStatus
from pathlib import Path

from remote_eink.controllers.base import SleepyDisplayController
from remote_eink.controllers.cycling import AutoCyclingDisplayController
from remote_eink.storage.configuration import TinyDbConfigurationStore
from remote_eink.storage.image.memory import InMemoryImageStore
from remote_eink.transformers.rotate import ImageRotationAwareRotateImageTransformer
from test._common import AppTestBase
from test.drivers._common import DummyBaseDisplayDriver


class TestStoredDisplayConfiguration(AppTestBase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "configuration.json")
        self._create_frame()

    def _create_frame(self):
        store = TinyDbConfigurationStore(self.path, namespace="frame")
        self.rotation = ImageRotationAwareRotateImageTransformer(configuration_store=store)
        self.cycling = AutoCyclingDisplayController(
            DummyBaseDisplayDriver(),
            InMemoryImageStore(),
            identifier="frame",
            image_transformers=(self.rotation,),
            configuration_store=store,
            cycle_image_after_seconds=600,
            cycle_images=True,
        )
        self.frame = SleepyDisplayController(self.cycling)
        self.app_data.add_display_controller(self.frame)
        self.url = "/display/frame"
        self.configuration_url = f"{self.url}/controller/configuration"

    def _restart_frame(self):
        self.app_data.remove_display_controller(self.frame)
        self.frame.stop()
        self.cycling.stop()
        self._create_frame()

    def tearDown(self):
        self.frame.stop()
        self.cycling.stop()
        super().tearDown()

    def _patch_transformer(self, transformer_id, changes):
        response = self.client.patch(f"{self.url}/image-transformer/{transformer_id}", json=changes)
        self.assertEqual(HTTPStatus.OK, response.status_code, response.json)

    def _patch(self, property_name, value):
        response = self.client.patch(self.configuration_url, json={property_name: value})
        self.assertEqual(HTTPStatus.OK, response.status_code, response.json)

    def test_api_changes_survive_restart_with_constructor_defaults(self):
        self._patch("cycle_image_after_seconds", 120)
        self._patch("cycle_images_randomly", True)
        self._patch_transformer("rotate", {"configuration": {"angle": 90, "expand": False, "fill_color": "black"}})
        self.rotation.active = False

        self._restart_frame()

        for property_name, expected in (
            ("cycle_images", True),
            ("cycle_images_randomly", True),
            ("cycle_image_after_seconds", 120),
        ):
            response = self.client.get(self.configuration_url)
            self.assertEqual(HTTPStatus.OK, response.status_code)
            self.assertEqual(expected, response.json[property_name])
        response = self.client.get(f"{self.url}/image-transformer/rotate")
        self.assertEqual(HTTPStatus.OK, response.status_code)
        self.assertEqual({"angle": 90, "expand": False, "fill_color": "black"}, response.json["configuration"])
        self.assertFalse(response.json["active"])
        jobs = self.cycling._scheduler.get_jobs()
        self.assertEqual(1, len(jobs))
        self.assertEqual(120, jobs[0].trigger.interval.total_seconds())

    def test_disabled_cycling_survives_restart_and_preserves_other_properties(self):
        self._patch("cycle_images", False)
        self._patch("cycle_images_randomly", True)
        self._patch("cycle_image_after_seconds", 30)

        self._restart_frame()

        self.assertFalse(self.client.get(self.configuration_url).json["cycle_images"])
        self.assertTrue(self.client.get(self.configuration_url).json["cycle_images_randomly"])
        self.assertEqual(30, self.client.get(self.configuration_url).json["cycle_image_after_seconds"])
        self.assertFalse(self.cycling._scheduler.get_jobs())

    def test_invalid_changes_leave_saved_configuration_unchanged(self):
        self._patch_transformer("rotate", {"configuration": {"angle": 90}})
        before = dict(self.cycling.configuration_store)
        response = self.client.patch(
            f"{self.url}/image-transformer/rotate", json={"configuration": {"angle": 180, "unknown": True}}
        )
        self.assertEqual(HTTPStatus.BAD_REQUEST, response.status_code)
        response = self.client.patch(self.configuration_url, json={"cycle_image_after_seconds": 10**100})
        self.assertEqual(HTTPStatus.BAD_REQUEST, response.status_code)
        self.assertEqual(before, dict(TinyDbConfigurationStore(self.path, namespace="frame")))
        self._restart_frame()
        self.assertEqual(90, self.rotation.angle)

    def test_transformers_with_different_ids_have_independent_settings(self):
        store = self.cycling.configuration_store
        other = ImageRotationAwareRotateImageTransformer(identifier="other", angle=180, configuration_store=store)
        self.rotation.angle = 90
        self.assertEqual(180, other.angle)
        self.assertEqual(90, ImageRotationAwareRotateImageTransformer(configuration_store=store).angle)
