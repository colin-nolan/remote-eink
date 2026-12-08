import unittest
from io import BytesIO
from typing import override

from PIL import ExifTags
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, ImageType
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.transformers.base import InvalidConfigurationError
from remote_eink.transformers.greyscale import GreyscaleImageTransformer
from test.transformers.test_base import AbstractTest


def _to_image(image: PilImage.Image, image_type: ImageType = ImageType.PNG, **save_options) -> DataBasedImage:
    with BytesIO() as output:
        image.save(output, "JPEG" if image_type == ImageType.JPG else "PNG", **save_options)
        return DataBasedImage("photo", output.getvalue(), image_type, {"rotation": 90})


class TestGreyscaleImageTransformer(AbstractTest.TestImageTransformer[GreyscaleImageTransformer]):
    @override
    def create_image_transformer(self, *args, **kwargs) -> GreyscaleImageTransformer:
        return GreyscaleImageTransformer(*args, **kwargs)

    def test_colours_become_greys_of_the_same_brightness(self):
        original = PilImage.new("RGB", (4, 2), (200, 30, 30))
        original.paste((20, 160, 220), (2, 0, 4, 2))
        result = self.image_transformer.transform(_to_image(original))
        with PilImage.open(BytesIO(result.data)) as output:
            self.assertEqual("L", output.mode)
            self.assertEqual((4, 2), output.size)
            # Brightness as Pillow (and so the display drivers) measures it.
            self.assertEqual(original.convert("L").getpixel((0, 0)), output.getpixel((0, 0)))
            self.assertEqual(original.convert("L").getpixel((3, 1)), output.getpixel((3, 1)))
        self.assertEqual(ImageType.PNG, result.type)
        self.assertEqual("photo", result.identifier)
        self.assertEqual({"rotation": 90}, result.metadata)

    def test_keeps_transparency(self):
        original = PilImage.new("RGBA", (4, 2), (255, 0, 0, 0))
        original.paste((0, 0, 255, 255), (2, 0, 4, 2))
        with PilImage.open(BytesIO(self.image_transformer.transform(_to_image(original)).data)) as output:
            self.assertEqual("LA", output.mode)
            self.assertEqual(0, output.getpixel((0, 0))[1])
            self.assertEqual(255, output.getpixel((3, 0))[1])

    def test_keeps_orientation_for_later_transformers(self):
        original = PilImage.new("RGB", (4, 2), "red")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        result = self.image_transformer.transform(_to_image(original, ImageType.JPG, exif=exif))
        with PilImage.open(BytesIO(result.data)) as output:
            self.assertEqual(6, output.getexif().get(ExifTags.Base.Orientation))

    def test_has_no_settings(self):
        self.assertEqual({}, self.image_transformer.configuration)
        self.image_transformer.modify_configuration({})
        with self.assertRaises(InvalidConfigurationError):
            self.image_transformer.modify_configuration({"level": 1})

    def test_saved_active_state_takes_precedence(self):
        store = InMemoryConfigurationStore()
        GreyscaleImageTransformer(configuration_store=store).active = False
        self.assertFalse(GreyscaleImageTransformer(active=True, configuration_store=store).active)


if __name__ == "__main__":
    unittest.main()
