import unittest
from contextlib import nullcontext
from io import BytesIO
from unittest.mock import MagicMock, patch

from PIL import ExifTags
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, ImageType
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.transformers import resize
from remote_eink.transformers.resize import (
    ResizeImageTransformer,
    estimate_shrink_memory,
    limit_picture_size,
    resize_for_viewing,
)
from remote_eink.transformers.rotate import ImageRotationAwareRotateImageTransformer


class TestResizeImageTransformer(unittest.TestCase):
    def test_jpeg_orientation_and_picture_rotation_apply_after_resize(self):
        original = PilImage.new("RGB", (640, 360), "red")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        with BytesIO() as output:
            original.save(output, "JPEG", exif=exif)
            data = output.getvalue()
        image = DataBasedImage("photo", data, ImageType.JPG, {"rotation": 180})

        resized = ResizeImageTransformer(80).transform(image)
        rotated = ImageRotationAwareRotateImageTransformer().transform(resized)

        with PilImage.open(BytesIO(resized.data)) as result:
            self.assertEqual((80, 45), result.size)
            self.assertEqual(6, result.getexif().get(ExifTags.Base.Orientation))
        with PilImage.open(BytesIO(rotated.data)) as result:
            self.assertEqual((45, 80), result.size)
            self.assertIsNone(result.getexif().get(ExifTags.Base.Orientation))
        self.assertEqual(image.identifier, resized.identifier)
        self.assertEqual(image.metadata, resized.metadata)
        self.assertEqual(data, image.data)
        self.assertEqual(ImageType.JPG, image.type)

    def test_transparent_image_stays_transparent(self):
        original = PilImage.new("RGBA", (60, 120), (255, 0, 0, 0))
        with BytesIO() as output:
            original.save(output, "PNG")
            image = DataBasedImage("transparent", output.getvalue(), ImageType.PNG)

        resized = ResizeImageTransformer(20).transform(image)

        with PilImage.open(BytesIO(resized.data)) as result:
            self.assertEqual((10, 20), result.size)
            self.assertEqual(0, result.getpixel((5, 10))[-1])

    def test_already_small_image_keeps_its_encoded_bytes(self):
        original = PilImage.new("RGB", (80, 40), "white")
        with BytesIO() as output:
            original.save(output, "JPEG")
            image = DataBasedImage("small", output.getvalue(), ImageType.JPG)

        resized = ResizeImageTransformer(80).transform(image)

        self.assertEqual(image, resized)

    def test_active_state_is_kept_in_configuration_store(self):
        store = InMemoryConfigurationStore()
        ResizeImageTransformer(80, configuration_store=store).active = False
        self.assertFalse(ResizeImageTransformer(80, configuration_store=store).active)


class TestResizeForViewing(unittest.TestCase):
    def test_orientation_is_applied_and_output_is_jpeg(self):
        original = PilImage.new("RGB", (640, 360), "red")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        with BytesIO() as output:
            original.save(output, "JPEG", exif=exif)
            data = output.getvalue()
        image = DataBasedImage("photo", data, ImageType.JPG, {"rotation": 180})

        resized = resize_for_viewing(image, 80)

        self.assertEqual(ImageType.JPG, resized.type)
        with PilImage.open(BytesIO(resized.data)) as result:
            self.assertEqual("JPEG", result.format)
            self.assertEqual((45, 80), result.size)
            self.assertIsNone(result.getexif().get(ExifTags.Base.Orientation))
        self.assertEqual(image.identifier, resized.identifier)
        self.assertEqual(image.metadata, resized.metadata)
        self.assertEqual(data, image.data)

    def test_transparent_image_is_png(self):
        original = PilImage.new("RGBA", (60, 120), (255, 0, 0, 0))
        with BytesIO() as output:
            original.save(output, "PNG")
            image = DataBasedImage("transparent", output.getvalue(), ImageType.PNG)

        resized = resize_for_viewing(image, 20)

        self.assertEqual(ImageType.PNG, resized.type)
        with PilImage.open(BytesIO(resized.data)) as result:
            self.assertEqual((10, 20), result.size)
            self.assertEqual(0, result.getpixel((5, 10))[-1])

    def test_already_small_image_keeps_its_encoded_bytes(self):
        original = PilImage.new("RGB", (80, 40), "white")
        with BytesIO() as output:
            original.save(output, "WEBP")
            image = DataBasedImage("small", output.getvalue(), ImageType.WEBP)

        self.assertEqual(image, resize_for_viewing(image, 80))

    def test_rejects_non_positive_edge(self):
        image = DataBasedImage("small", b"", ImageType.PNG)
        with self.assertRaises(ValueError):
            resize_for_viewing(image, 0)


def _encode(picture: PilImage.Image, image_format: str, **options) -> bytes:
    with BytesIO() as output:
        picture.save(output, image_format, **options)
        return output.getvalue()


def _estimate(data: bytes, max_edge: int) -> int:
    with PilImage.open(BytesIO(data)) as source:
        return estimate_shrink_memory(source, max_edge)


class TestEstimateShrinkMemory(unittest.TestCase):
    picture = PilImage.new("RGB", (1600, 1200), "teal")

    def test_baseline_jpeg_is_decoded_at_a_fraction_of_its_size(self):
        whole = 1600 * 1200 * 4
        self.assertLess(_estimate(_encode(self.picture, "JPEG"), 200), whole / 4)
        self.assertGreater(_estimate(_encode(self.picture, "JPEG"), 1000), whole)

    def test_progressive_jpeg_needs_its_whole_picture(self):
        baseline = _estimate(_encode(self.picture, "JPEG"), 200)
        progressive = _estimate(_encode(self.picture, "JPEG", progressive=True), 200)
        # Two bytes for each of 1.5 samples per pixel (4:2:0 colour).
        self.assertEqual(baseline + 1600 * 1200 * 3, progressive)

    def test_other_formats_are_decoded_whole(self):
        self.assertGreater(_estimate(_encode(self.picture, "PNG"), 200), 1600 * 1200 * 4)

    def test_transparency_doubles_the_decoded_picture(self):
        opaque = _estimate(_encode(self.picture, "PNG"), 200)
        transparent = _estimate(_encode(self.picture.convert("RGBA"), "PNG"), 200)
        self.assertEqual(opaque + 1600 * 1200 * 4, transparent)

    def test_decoders_with_their_own_buffers_need_more(self):
        png = _estimate(_encode(self.picture, "PNG"), 200)
        self.assertEqual(png + 1600 * 1200 * 4, _estimate(_encode(self.picture, "HEIF"), 200))
        self.assertEqual(png + 1600 * 1200 * 12, _estimate(_encode(self.picture, "WEBP"), 200))


class TestPictureMemory(unittest.TestCase):
    def test_shrinking_reserves_its_memory(self):
        data = _encode(PilImage.new("RGB", (400, 300), "red"), "PNG")
        image = DataBasedImage("photo", data, ImageType.PNG)
        for name, shrink in (
            ("resize_for_viewing", lambda: resize_for_viewing(image, 100)),
            ("limit_picture_size", lambda: limit_picture_size(image, 100)),
            ("transformer", lambda: ResizeImageTransformer(100).transform(image)),
        ):
            with self.subTest(name), patch.object(resize, "picture_memory") as memory:
                memory.reserve = MagicMock(return_value=nullcontext())
                shrink()
                memory.reserve.assert_called_once()
                needed = memory.reserve.call_args.args[0]
                self.assertGreaterEqual(needed, _estimate(data, 100))
                self.assertEqual(len(data), memory.reserve.call_args.kwargs["held"])

    def test_small_pictures_need_no_reservation(self):
        image = DataBasedImage("photo", _encode(PilImage.new("RGB", (40, 30)), "PNG"), ImageType.PNG)
        with patch.object(resize, "picture_memory") as memory:
            resize_for_viewing(image, 100)
            limit_picture_size(image, 100)
            ResizeImageTransformer(100).transform(image)
        memory.reserve.assert_not_called()


class TestLimitPictureSize(unittest.TestCase):
    def test_large_picture_is_kept_as_jpeg_of_the_largest_size_allowed(self):
        original = PilImage.new("RGB", (640, 360), "red")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        exif[ExifTags.Base.Make] = "Camera"
        image = DataBasedImage("photo", _encode(original, "HEIF", exif=exif), ImageType.HEIC, {"rotation": 90})

        limited = limit_picture_size(image, 320)

        self.assertEqual(ImageType.JPG, limited.type)
        self.assertEqual("photo", limited.identifier)
        self.assertEqual({"rotation": 90}, limited.metadata)
        with PilImage.open(BytesIO(limited.data)) as result:
            self.assertEqual("JPEG", result.format)
            self.assertFalse(result.info.get("progressive"))
            self.assertEqual("Camera", result.getexif().get(ExifTags.Base.Make))
            self.assertEqual(320, max(result.size))

    def test_orientation_is_left_for_the_rotation_transformer(self):
        original = PilImage.new("RGB", (640, 360), "red")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        image = DataBasedImage("photo", _encode(original, "JPEG", exif=exif), ImageType.JPG)

        limited = limit_picture_size(image, 320)

        with PilImage.open(BytesIO(limited.data)) as result:
            self.assertEqual((320, 180), result.size)
            self.assertEqual(6, result.getexif().get(ExifTags.Base.Orientation))

    def test_transparent_picture_is_kept_as_png(self):
        image = DataBasedImage(
            "clear", _encode(PilImage.new("RGBA", (200, 100), (0, 0, 255, 0)), "WEBP"), ImageType.WEBP
        )

        limited = limit_picture_size(image, 50)

        self.assertEqual(ImageType.PNG, limited.type)
        with PilImage.open(BytesIO(limited.data)) as result:
            self.assertEqual((50, 25), result.size)
            self.assertEqual(0, result.getpixel((25, 12))[-1])

    def test_grey_picture_stays_grey(self):
        image = DataBasedImage("grey", _encode(PilImage.new("L", (200, 100), 128), "PNG"), ImageType.PNG)
        with PilImage.open(BytesIO(limit_picture_size(image, 50).data)) as result:
            self.assertEqual("L", result.mode)

    def test_picture_within_the_limit_is_kept_as_it_is(self):
        image = DataBasedImage("photo", _encode(PilImage.new("RGB", (200, 100)), "HEIF"), ImageType.HEIC)
        self.assertIs(image, limit_picture_size(image, 200))

    def test_rejects_non_positive_edge(self):
        image = DataBasedImage("photo", _encode(PilImage.new("RGB", (20, 10)), "PNG"), ImageType.PNG)
        with self.assertRaises(ValueError):
            limit_picture_size(image, 0)
