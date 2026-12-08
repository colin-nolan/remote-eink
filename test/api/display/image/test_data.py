from http import HTTPStatus
from io import BytesIO
from uuid import uuid4

from PIL import Image as PilImage

from remote_eink.api.display._common import ImageTypeToMimeTypes
from remote_eink.images import DataBasedImage, ImageType
from remote_eink.transformers import ImageTypeToPillowFormat
from remote_eink.transformers.simple import SimpleImageTransformer
from test._common import create_image
from test.api.display.image._common import BaseTestDisplayImage
from test.storage._common import BLACK_IMAGE, WHITE_IMAGE


class TestDisplayImageData(BaseTestDisplayImage):
    """
    Tests for the `/display/{displayId}/image/data` endpoint.
    """

    def test_get(self):
        for image_type in ImageType:
            with self.subTest(image_type=image_type.name):
                display_controller = self.create_display_controller()
                image = create_image(image_type=image_type)
                display_controller.image_store.add(image)
                result = self.client.get(f"/display/{display_controller.identifier}/image/{image.identifier}/data")
                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertIn(result.mimetype, ImageTypeToMimeTypes[image_type])
                self.assertEqual(display_controller.image_store.get(image.identifier).data, result.data)

    def test_get_with_max_edge(self):
        with BytesIO() as output:
            PilImage.new("RGB", (400, 200), "blue").save(output, "PNG")
            image = DataBasedImage(str(uuid4()), output.getvalue(), ImageType.PNG)
        self.display_controller.image_store.add(image)

        result = self.client.get(
            f"/display/{self.display_controller.identifier}/image/{image.identifier}/data?maxEdge=100"
        )

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual("image/jpeg", result.mimetype)
        with PilImage.open(BytesIO(result.data)) as returned:
            self.assertEqual((100, 50), returned.size)
        self.assertEqual(image.data, self.display_controller.image_store.get(image.identifier).data)

    def test_get_with_max_edge_converts_formats_browsers_may_not_show(self):
        for image_type in (ImageType.AVIF, ImageType.HEIC):
            with self.subTest(image_type=image_type.name):
                with BytesIO() as output:
                    PilImage.new("RGB", (400, 200), "blue").save(output, ImageTypeToPillowFormat[image_type])
                    image = DataBasedImage(str(uuid4()), output.getvalue(), image_type)
                self.display_controller.image_store.add(image)

                result = self.client.get(
                    f"/display/{self.display_controller.identifier}/image/{image.identifier}/data?maxEdge=100"
                )

                self.assertEqual(HTTPStatus.OK, result.status_code)
                self.assertEqual("image/jpeg", result.mimetype)
                with PilImage.open(BytesIO(result.data)) as returned:
                    self.assertEqual((100, 50), returned.size)

    def test_get_with_max_edge_larger_than_image(self):
        image = create_image()
        self.display_controller.image_store.add(image)

        result = self.client.get(
            f"/display/{self.display_controller.identifier}/image/{image.identifier}/data?maxEdge=100000"
        )

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(image.data, result.data)

    def test_get_with_invalid_max_edge(self):
        image = create_image()
        self.display_controller.image_store.add(image)
        for max_edge in ("0", "-1", "big"):
            with self.subTest(max_edge=max_edge):
                result = self.client.get(
                    f"/display/{self.display_controller.identifier}/image/{image.identifier}/data?maxEdge={max_edge}"
                )
                self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_get_when_does_not_exist(self):
        controller = self.create_display_controller()
        result = self.client.get(f"/display/{controller.identifier}/image/does-not-exist/data")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_get_screen_view(self):
        controller = self.create_display_controller(
            image_transformers=[SimpleImageTransformer(lambda _: BLACK_IMAGE, identifier="blacken")]
        )
        controller.image_store.add(WHITE_IMAGE)

        result = self.client.get(f"/display/{controller.identifier}/image/{WHITE_IMAGE.identifier}/data?view=screen")

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual("image/png", result.mimetype)
        self.assertEqual(BLACK_IMAGE.data, result.data)
        self.assertEqual("no-cache", result.headers["Cache-Control"])

        # A different address for the same view, so that a client asks again rather than using a stored copy.
        again = self.client.get(f"/display/{controller.identifier}/image/{WHITE_IMAGE.identifier}/data?view=screen&v=2")
        self.assertEqual(BLACK_IMAGE.data, again.data)
        # Nothing is displayed.
        self.assertIsNone(controller.current_image)

    def test_get_original_view(self):
        controller = self.create_display_controller(
            image_transformers=[SimpleImageTransformer(lambda _: BLACK_IMAGE, identifier="blacken")]
        )
        controller.image_store.add(WHITE_IMAGE)

        result = self.client.get(f"/display/{controller.identifier}/image/{WHITE_IMAGE.identifier}/data?view=original")

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(WHITE_IMAGE.data, result.data)

    def test_get_screen_view_when_does_not_exist(self):
        controller = self.create_display_controller()
        result = self.client.get(f"/display/{controller.identifier}/image/does-not-exist/data?view=screen")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)
        self.assertEqual("Image not found: does-not-exist", result.get_data(as_text=True))

    def test_get_with_invalid_view(self):
        self.display_controller.image_store.add(WHITE_IMAGE)
        for query in ("view=other", "view=screen&maxEdge=100"):
            with self.subTest(query=query):
                result = self.client.get(
                    f"/display/{self.display_controller.identifier}/image/{WHITE_IMAGE.identifier}/data?{query}"
                )
                self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_put(self):
        image = DataBasedImage(str(uuid4()), WHITE_IMAGE.data, WHITE_IMAGE.type)
        self.display_controller.image_store.add(image)

        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/{image.identifier}/data",
            data=BytesIO(BLACK_IMAGE.data),
            content_type=ImageTypeToMimeTypes[BLACK_IMAGE.type][0],
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(
            DataBasedImage(image.identifier, BLACK_IMAGE.data, BLACK_IMAGE.type),
            self.display_controller.image_store.get(image.identifier),
        )

    def test_put_when_image_not_exist(self):
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image/does-not-exist/data",
            data=BytesIO(BLACK_IMAGE.data),
            content_type=ImageTypeToMimeTypes[BLACK_IMAGE.type][0],
        )
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)
