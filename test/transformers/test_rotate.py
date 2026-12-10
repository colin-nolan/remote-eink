import itertools
import math
import unittest
from abc import ABCMeta
from io import BytesIO
from typing import override

from PIL import ExifTags
from PIL import Image as PilImage

from remote_eink.images import FunctionBasedImage, Image, ImageType
from remote_eink.transformers import ImageTypeToPillowFormat
from remote_eink.transformers.base import InvalidConfigurationError
from remote_eink.transformers.rotate import (
    ROTATION_METADATA_KEY,
    ImageRotationAwareRotateImageTransformer,
    RotateConfigurationParameter,
    RotateImageTransformer,
)
from test.storage._common import WHITE_IMAGE
from test.transformers.test_base import AbstractTest

EXAMPLE_ANGLE = 10
EXAMPLE_EXPAND = False
EXAMPLE_FILL_COLOR = "silver"


def _get_size(image: Image) -> tuple[int, int]:
    """
    Gets size of the given image.
    :param image: image to get size of
    :return: width, height tuple
    """
    return PilImage.open(BytesIO(image.data)).size


def _calculate_new_size(image_size: tuple[int, int], angle: float) -> tuple[int, int]:
    """
    Calculates horizontal and vertical size of an image of the given size after it has been rotated by the given
    angle.
    :param image_size: original image size width, height tuple
    :param angle: rotation angle in degrees
    :return: width, height tuple after translation
    """
    new_width = abs(image_size[0] * math.cos(math.radians(angle))) + abs(image_size[1] * math.sin(math.radians(angle)))
    new_height = abs(image_size[0] * math.sin(math.radians(angle))) + abs(image_size[1] * math.cos(math.radians(angle)))
    return int(new_width), int(new_height)


class BaseTest[RotatingImageTransformerType: RotateImageTransformer](
    AbstractTest.TestImageTransformer[RotatingImageTransformerType],
    metaclass=ABCMeta,
):
    """
    Test for `RotateImageTransformer`.
    """

    def test_no_rotation(self):
        self.image_transformer.angle = 0
        image = self.image_transformer.transform(WHITE_IMAGE)
        self.assertEqual(WHITE_IMAGE.data, image.data)

    def test_transformed_image_unaffected_by_later_configuration_change(self):
        self.image_transformer.angle = 0
        self.image_transformer.expand = True
        image = self.image_transformer.transform(WHITE_IMAGE)
        self.image_transformer.modify_configuration({RotateConfigurationParameter.ANGLE.value: 45})
        self.assertEqual(WHITE_IMAGE.data, image.data)
        self.assertNotEqual(image, self.image_transformer.transform(WHITE_IMAGE))

    def test_applies_exif_orientation(self):
        # Stored sideways (20x10) with EXIF orientation 8: shown upright, it is 10x20
        sideways = PilImage.new("RGB", (20, 10), "red")
        exif = sideways.getexif()
        exif[ExifTags.Base.Orientation] = 8
        data = BytesIO()
        sideways.save(data, "JPEG", exif=exif)
        image = FunctionBasedImage("oriented", lambda: data.getvalue(), ImageType.JPG)
        self.image_transformer.expand = True
        for angle, expected_size in ((0, (10, 20)), (90, (20, 10)), (180, (10, 20))):
            with self.subTest(angle=angle):
                self.image_transformer.angle = angle
                transformed = PilImage.open(BytesIO(self.image_transformer.transform(image).data))
                self.assertEqual(expected_size, transformed.size)
                # Applied once: the result carries no orientation for a viewer to apply again
                self.assertIn(transformed.getexif().get(ExifTags.Base.Orientation, 1), (1, None))

    def test_rotate_keeps_format(self):
        self.image_transformer.angle = 90
        self.image_transformer.expand = True
        for image_type in (ImageType.AVIF, ImageType.HEIC):
            with self.subTest(image_type=image_type.name), BytesIO() as output:
                PilImage.new("RGB", (20, 10), "red").save(output, ImageTypeToPillowFormat[image_type])
                image = FunctionBasedImage("image", lambda data=output.getvalue(): data, image_type)
                transformed = PilImage.open(BytesIO(self.image_transformer.transform(image).data))
                self.assertEqual(ImageTypeToPillowFormat[image_type], transformed.format)
                self.assertEqual((10, 20), transformed.size)

    def test_rotate_no_expand(self):
        self.image_transformer.angle = 90
        self.image_transformer.expand = False
        image = self.image_transformer.transform(WHITE_IMAGE)
        self.assertEqual(_get_size(WHITE_IMAGE), _get_size(image))

    def test_fill_colour(self):
        self.image_transformer.angle = 45
        self.image_transformer.fill_color = "black"
        self.image_transformer.expand = True
        assert len(PilImage.open(BytesIO(WHITE_IMAGE.data)).getcolors()) == 1
        image = self.image_transformer.transform(WHITE_IMAGE)

        new_colours = PilImage.open(BytesIO(image.data)).getcolors()
        two_primary_colours = list(itertools.islice(sorted(new_colours, key=lambda y: y[0], reverse=True), 2))
        self.assertCountEqual(((0, 0, 0), (255, 255, 255)), (x[1] for x in two_primary_colours))

    def test_configuration(self):
        image_transformer = self.create_image_transformer(
            angle=EXAMPLE_ANGLE, expand=EXAMPLE_EXPAND, fill_color=EXAMPLE_FILL_COLOR
        )
        self.assertEqual(
            {
                RotateConfigurationParameter.ANGLE.value: EXAMPLE_ANGLE,
                RotateConfigurationParameter.EXPAND.value: EXAMPLE_EXPAND,
                RotateConfigurationParameter.FILL_COLOR.value: EXAMPLE_FILL_COLOR,
            },
            image_transformer.configuration,
        )

    def test_modify_configuration(self):
        image_transformer = self.create_image_transformer(
            angle=EXAMPLE_ANGLE, expand=EXAMPLE_EXPAND, fill_color=EXAMPLE_FILL_COLOR
        )
        assert image_transformer.configuration != self.image_transformer.configuration
        image_transformer.modify_configuration(self.image_transformer.configuration)
        self.assertEqual(self.image_transformer.configuration, image_transformer.configuration)

    def test_modify_configuration_partially(self):
        image_transformer = self.create_image_transformer(angle=EXAMPLE_ANGLE)
        assert image_transformer.expand != EXAMPLE_EXPAND and image_transformer.fill_color != EXAMPLE_FILL_COLOR
        image_transformer.modify_configuration(
            {
                RotateConfigurationParameter.EXPAND.value: EXAMPLE_EXPAND,
                RotateConfigurationParameter.FILL_COLOR.value: EXAMPLE_FILL_COLOR,
            }
        )
        self.assertEqual(
            {
                RotateConfigurationParameter.ANGLE.value: EXAMPLE_ANGLE,
                RotateConfigurationParameter.EXPAND.value: EXAMPLE_EXPAND,
                RotateConfigurationParameter.FILL_COLOR.value: EXAMPLE_FILL_COLOR,
            },
            image_transformer.configuration,
        )

    def test_invalid_configuration_changes_nothing(self):
        configuration = self.image_transformer.configuration
        for invalid in (
            {RotateConfigurationParameter.ANGLE.value: "90"},
            {RotateConfigurationParameter.ANGLE.value: True},
            {RotateConfigurationParameter.ANGLE.value: math.inf},
            {RotateConfigurationParameter.EXPAND.value: "yes"},
            {RotateConfigurationParameter.EXPAND.value: 1},
            {RotateConfigurationParameter.FILL_COLOR.value: 1},
            {RotateConfigurationParameter.FILL_COLOR.value: "not-a-colour"},
            {RotateConfigurationParameter.ANGLE.value: 90, "unknown": 1},
        ):
            with self.subTest(configuration=invalid):
                with self.assertRaises(InvalidConfigurationError):
                    self.image_transformer.modify_configuration(invalid)
                self.assertEqual(configuration, self.image_transformer.configuration)

    def test_rejection_explains_each_invalid_setting(self):
        with self.assertRaises(InvalidConfigurationError) as raised:
            self.image_transformer.modify_configuration(
                {RotateConfigurationParameter.EXPAND.value: "yes", RotateConfigurationParameter.FILL_COLOR.value: "?"}
            )
        self.assertEqual(
            "expand must be true or false; fill_color must be a colour, such as white or #ffffff",
            raised.exception.details,
        )

    def test_rejects_invalid_defaults(self):
        with self.assertRaises(ValueError):
            self.create_image_transformer(fill_color="not-a-colour")

    def test_schema_describes_settings(self):
        schema = self.image_transformer.configuration_schema
        self.assertEqual(set(self.image_transformer.configuration), set(schema["properties"]))
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual("color", schema["properties"][RotateConfigurationParameter.FILL_COLOR.value]["format"])


class TestRotateImageTransformer(BaseTest[RotateImageTransformer]):
    """
    Tests for `RotateImageTransformer`.
    """

    @override
    def create_image_transformer(self, *args, **kwargs) -> RotateImageTransformer:
        return RotateImageTransformer(*args, **kwargs)

    def test_rotate(self):
        self.image_transformer.expand = True
        for i in range(-360, 361, 90):
            with self.subTest(angle=i):
                self.image_transformer.angle = i
                expected_size = _calculate_new_size(_get_size(WHITE_IMAGE), i)
                image = self.image_transformer.transform(WHITE_IMAGE)
                self.assertEqual(expected_size, _get_size(image))


class TestImageRotationAwareRotateImageTransformer(BaseTest[ImageRotationAwareRotateImageTransformer]):
    """
    Tests for `ImageRotationAwareRotateImageTransformer`.
    """

    @override
    def create_image_transformer(self, *args, **kwargs) -> RotateImageTransformer:
        return ImageRotationAwareRotateImageTransformer(*args, **kwargs)

    def test_rotate(self):
        self.image_transformer.angle = 45
        image = FunctionBasedImage(
            WHITE_IMAGE.identifier,
            lambda: WHITE_IMAGE.data,
            WHITE_IMAGE.type,
            {**WHITE_IMAGE.metadata, ROTATION_METADATA_KEY: 45},
        )
        rotated_image = self.image_transformer.transform(image)
        expected_size = _calculate_new_size(_get_size(image), 45 + 45)
        self.assertEqual(expected_size, _get_size(rotated_image))


del BaseTest

if __name__ == "__main__":
    unittest.main()
