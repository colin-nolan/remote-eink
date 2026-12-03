import json
from http import HTTPStatus
from io import BytesIO

from remote_eink.images import ImageType
from remote_eink.transformers.rotate import ROTATION_METADATA_KEY
from test._common import create_image
from test.api.display.image._common import BaseTestDisplayImage


class TestDisplayImageMetadata(BaseTestDisplayImage):
    """
    Tests for the `/display/{displayId}/image/metadata` endpoint.
    """

    def test_get(self):
        for image_type in ImageType:
            with self.subTest(image_type=image_type.name):
                display_controller = self.create_display_controller()
                image = create_image(image_type=image_type)
                display_controller.image_store.add(image)
                result = self.client.get(f"/display/{display_controller.identifier}/image/{image.identifier}/metadata")
                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertEqual(display_controller.image_store.get(image.identifier).metadata, result.json)

    def test_get_when_does_not_exist(self):
        controller = self.create_display_controller()
        result = self.client.get(f"/display/{controller.identifier}/image/does-not-exist/metadata")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_put(self):
        self.display_controller.image_store.add(self.image)
        new_metadata = {"this": "that"}
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/{self.image.identifier}/metadata",
            data=BytesIO(str.encode(json.dumps(new_metadata))),
            content_type="application/json",
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(new_metadata, self.display_controller.image_store.get(self.image.identifier).metadata)

    def test_put_when_image_not_exist(self):
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/does-not-exist/metadata",
            data=BytesIO(str.encode(json.dumps({}))),
            content_type="application/json",
        )
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_put_keeps_image_position(self):
        images = [create_image() for _ in range(3)]
        for image in images:
            self.display_controller.image_store.add(image)
        order = [image.identifier for image in self.display_controller.image_store.list()]
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/{order[0]}/metadata",
            json={ROTATION_METADATA_KEY: 90},
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(order, [image.identifier for image in self.display_controller.image_store.list()])

    def test_put_redraws_displayed_image(self):
        self.display_controller.image_store.add(self.image)
        self.display_controller.display(self.image.identifier)
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/{self.image.identifier}/metadata",
            json={ROTATION_METADATA_KEY: 180},
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(self.image.identifier, self.display_controller.current_image.identifier)
        self.assertEqual({ROTATION_METADATA_KEY: 180}, self.display_controller.current_image.metadata)
        self.assertIsNotNone(self.display_controller.driver.image)

    def test_put_rejects_non_numeric_rotation(self):
        self.display_controller.image_store.add(self.image)
        for rotation in ("90", True, [90]):
            with self.subTest(rotation=rotation):
                result = self.client.put(
                    f"/display/{self.display_controller.identifier}/image/{self.image.identifier}/metadata",
                    json={ROTATION_METADATA_KEY: rotation},
                )
                self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
        self.assertEqual(self.image.metadata, self.display_controller.image_store.get(self.image.identifier).metadata)
