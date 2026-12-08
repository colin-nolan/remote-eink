import random
import unittest
from io import BytesIO
from typing import override

from PIL import ExifTags, ImageDraw, ImageStat
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, ImageType
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.transformers.base import InvalidConfigurationError
from remote_eink.transformers.contrast import ContrastImageTransformer
from test.transformers.test_base import AbstractTest

_WIDTH, _HEIGHT, _HORIZON = 320, 200, 90
_SKY = (0, 0, _WIDTH, _HORIZON - 10)
_GROUND = (0, _HORIZON + 10, _WIDTH, _HEIGHT)


def _landscape() -> PilImage.Image:
    """A very bright, faintly textured sky over a very dark, faintly textured foreground."""
    generator = random.Random(1)
    image = PilImage.new("RGB", (_WIDTH, _HEIGHT))
    draw = ImageDraw.Draw(image)
    for y in range(_HEIGHT):
        for x in range(0, _WIDTH, 2):
            value = 240 + generator.randint(0, 15) if y < _HORIZON else 10 + generator.randint(0, 15)
            draw.line([(x, y), (x + 1, y)], fill=(value, value, value))
    return image


def _to_image(image: PilImage.Image, image_type: ImageType = ImageType.PNG, **save_options) -> DataBasedImage:
    with BytesIO() as output:
        image.save(output, "JPEG" if image_type == ImageType.JPG else "PNG", **save_options)
        return DataBasedImage("photo", output.getvalue(), image_type, {"rotation": 90})


def _brightness(image: DataBasedImage) -> PilImage.Image:
    with PilImage.open(BytesIO(image.data)) as result:
        return result.convert("L")


class TestContrastImageTransformer(AbstractTest.TestImageTransformer[ContrastImageTransformer]):
    @override
    def create_image_transformer(self, *args, **kwargs) -> ContrastImageTransformer:
        return ContrastImageTransformer(*args, **kwargs)

    def test_evens_out_bright_sky_and_dark_foreground(self):
        original = _landscape()
        result = _brightness(self.image_transformer.transform(_to_image(original)))

        before = original.convert("L")
        sky_before, sky_after = (ImageStat.Stat(image.crop(_SKY)) for image in (before, result))
        ground_before, ground_after = (ImageStat.Stat(image.crop(_GROUND)) for image in (before, result))
        self.assertLess(sky_after.mean[0], sky_before.mean[0] - 40)
        self.assertGreater(ground_after.mean[0], ground_before.mean[0] + 40)
        # Detail within each area is kept (and made to stand out), rather than smoothed away.
        self.assertGreater(sky_after.stddev[0], sky_before.stddev[0])
        self.assertGreater(ground_after.stddev[0], ground_before.stddev[0])

    def test_no_halo_at_edges(self):
        result = _brightness(self.image_transformer.transform(_to_image(_landscape())))
        # Just above the horizon, the sky is as bright as the rest of the sky (a halo would make it brighter).
        near_horizon = ImageStat.Stat(result.crop((0, _HORIZON - 6, _WIDTH, _HORIZON - 1))).mean[0]
        sky = ImageStat.Stat(result.crop((0, 10, _WIDTH, _HORIZON - 30))).mean[0]
        self.assertLess(abs(near_horizon - sky), 10)

    def test_stronger_setting_evens_out_more(self):
        image = _to_image(_landscape())
        differences = []
        for strength in (0.0, 0.5, 1.0):
            self.image_transformer.modify_configuration({"strength": strength})
            result = _brightness(self.image_transformer.transform(image))
            sky, ground = (ImageStat.Stat(result.crop(area)).mean[0] for area in (_SKY, _GROUND))
            differences.append(sky - ground)
        self.assertGreater(differences[0], differences[1])
        self.assertGreater(differences[1], differences[2])
        self.assertLess(abs(differences[2]), 15)

    def test_keeps_size_identity_and_metadata(self):
        image = _to_image(_landscape(), ImageType.JPG)
        result = self.image_transformer.transform(image)
        self.assertEqual(image.identifier, result.identifier)
        self.assertEqual(image.metadata, result.metadata)
        self.assertEqual(ImageType.PNG, result.type)
        with PilImage.open(BytesIO(result.data)) as output:
            self.assertEqual((_WIDTH, _HEIGHT), output.size)

    def test_keeps_colour(self):
        red = PilImage.new("RGB", (_WIDTH, _HEIGHT), (200, 30, 30))
        ImageDraw.Draw(red).rectangle(_GROUND, fill=(60, 10, 10))
        with PilImage.open(BytesIO(self.image_transformer.transform(_to_image(red)).data)) as result:
            r, g, b = result.convert("RGB").getpixel((_WIDTH // 2, 20))
        self.assertGreater(r, g + 50)
        self.assertGreater(r, b + 50)

    def test_keeps_transparency(self):
        image = PilImage.new("RGBA", (_WIDTH, _HEIGHT), (255, 255, 255, 0))
        ImageDraw.Draw(image).rectangle(_GROUND, fill=(20, 20, 20, 255))
        with PilImage.open(BytesIO(self.image_transformer.transform(_to_image(image)).data)) as result:
            self.assertEqual(0, result.convert("RGBA").getpixel((5, 5))[3])
            self.assertEqual(255, result.convert("RGBA").getpixel((5, _HEIGHT - 5))[3])

    def test_keeps_orientation_for_later_transformers(self):
        original = _landscape()
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        result = self.image_transformer.transform(_to_image(original, ImageType.JPG, exif=exif))
        with PilImage.open(BytesIO(result.data)) as output:
            self.assertEqual(6, output.getexif().get(ExifTags.Base.Orientation))

    def test_handles_tiny_and_uniform_images(self):
        for size in ((1, 1), (3, 2)):
            for colour in ("black", "white", (90, 90, 90)):
                with self.subTest(size=size, colour=colour):
                    result = self.image_transformer.transform(_to_image(PilImage.new("RGB", size, colour)))
                    with PilImage.open(BytesIO(result.data)) as output:
                        self.assertEqual(size, output.size)

    def test_configuration(self):
        self.assertEqual({"strength": 0.5, "detail": 1.5}, self.image_transformer.configuration)
        self.image_transformer.modify_configuration({"strength": 1, "detail": 0})
        self.assertEqual({"strength": 1.0, "detail": 0.0}, self.image_transformer.configuration)
        self.assertIn("strength 1", self.image_transformer.description)

    def test_invalid_configuration_changes_nothing(self):
        for configuration in (
            {"strength": -0.1},
            {"strength": 1.1},
            {"strength": "0.5"},
            {"strength": True},
            {"strength": float("nan")},
            {"detail": -1},
            {"detail": ContrastImageTransformer.MAX_DETAIL + 1},
            {"detail": None},
            {"strength": 0.2, "detail": float("inf")},
            {"strength": 0.2, "unknown": 1},
        ):
            with self.subTest(configuration=configuration):
                with self.assertRaises(InvalidConfigurationError):
                    self.image_transformer.modify_configuration(configuration)
                self.assertEqual({"strength": 0.5, "detail": 1.5}, self.image_transformer.configuration)

    def test_rejects_invalid_defaults(self):
        with self.assertRaises(ValueError):
            ContrastImageTransformer(strength=2)

    def test_saved_configuration_takes_precedence(self):
        store = InMemoryConfigurationStore()
        ContrastImageTransformer(configuration_store=store).modify_configuration({"strength": 0.8})
        restored = ContrastImageTransformer(strength=0.1, configuration_store=store)
        self.assertEqual(0.8, restored.strength)

    def test_schema_matches_accepted_values(self):
        properties = self.image_transformer.configuration_schema["properties"]
        self.assertEqual({"strength", "detail"}, set(properties))
        for name, schema in properties.items():
            with self.subTest(name=name):
                self.assertEqual("number", schema["type"])
                self.image_transformer.modify_configuration({name: schema["minimum"]})
                self.image_transformer.modify_configuration({name: schema["maximum"]})
                with self.assertRaises(InvalidConfigurationError):
                    self.image_transformer.modify_configuration({name: schema["maximum"] + 0.01})
                with self.assertRaises(InvalidConfigurationError):
                    self.image_transformer.modify_configuration({name: schema["minimum"] - 0.01})


if __name__ == "__main__":
    unittest.main()
