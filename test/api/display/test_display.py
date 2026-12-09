import unittest
from http import HTTPStatus
from threading import Event, Thread
from unittest.mock import patch

from test._common import AppTestBase
from test.drivers._common import DummyBaseDisplayDriver


class TestDisplayApi(AppTestBase):
    """
    Tests for the `/display` endpoint.
    """

    def test_list(self):
        for _ in range(10):
            self.create_display_controller()
        result = self.client.get("/display")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertCountEqual(
            [{"id": controller.identifier} for controller in self.display_controllers.values()], result.json
        )

    def test_get(self):
        for _ in range(5):
            self.create_display_controller()
        display_controller = self.create_display_controller(number_of_images=10)
        for _ in range(5):
            self.create_display_controller()

        result = self.client.get(f"/display/{display_controller.identifier}")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(display_controller.identifier, result.json["id"])
        self.assertCountEqual(
            (image.identifier for image in display_controller.image_store.list()),
            (image["id"] for image in result.json["images"]),
        )
        self.assertIs(False, result.json["drawing"])
        self.assertIs(False, result.json["sleeping"])

    def test_get_while_sleeping(self):
        display_controller = self.create_display_controller(number_of_images=1)
        display_controller.driver.sleep()
        self.assertIs(True, self.client.get(f"/display/{display_controller.identifier}").json["sleeping"])
        display_controller.driver.wake()
        self.assertIs(False, self.client.get(f"/display/{display_controller.identifier}").json["sleeping"])

    def test_get_while_drawing(self):
        display_controller = self.create_display_controller(number_of_images=1)
        image_id = display_controller.image_store.list()[0].identifier
        started, finish = Event(), Event()

        def draw(driver, image_data):
            started.set()
            finish.wait(timeout=10)

        # As when the frame draws by itself (e.g. when cycling), in another thread.
        with patch.object(DummyBaseDisplayDriver, "_display", draw):
            thread = Thread(target=display_controller.display, args=(image_id,))
            thread.start()
            try:
                self.assertTrue(started.wait(timeout=10))
                self.assertIs(True, self.client.get(f"/display/{display_controller.identifier}").json["drawing"])
            finally:
                finish.set()
                thread.join(timeout=10)
        self.assertIs(False, self.client.get(f"/display/{display_controller.identifier}").json["drawing"])

    def test_get_not_exist(self):
        result = self.client.get("/display/does-not-exist")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_get_with_no_images(self):
        display_controller = self.create_display_controller(number_of_images=0)
        result = self.client.get(f"/display/{display_controller.identifier}")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual([], result.json["images"])
        self.assertIsNone(result.json["currentImage"])


if __name__ == "__main__":
    unittest.main()
