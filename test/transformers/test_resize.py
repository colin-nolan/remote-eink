import unittest
from io import BytesIO

from PIL import ExifTags
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, ImageType
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.transformers.resize import ResizeImageTransformer, resize_for_viewing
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
