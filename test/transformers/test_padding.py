import unittest
from io import BytesIO
from typing import override

from PIL import ExifTags, ImageOps
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, ImageType
from remote_eink.storage.configuration import InMemoryConfigurationStore
from remote_eink.transformers.base import InvalidConfigurationError
from remote_eink.transformers.padding import PaddingImageTransformer
from test.transformers.test_base import AbstractTest

_SIZE = (40, 20)
_NO_PADDING = {"top": 0, "bottom": 0, "left": 0, "right": 0}


def _to_image(image: PilImage.Image, image_type: ImageType = ImageType.PNG, **save_options) -> DataBasedImage:
    with BytesIO() as output:
        image.save(output, "JPEG" if image_type == ImageType.JPG else "PNG", **save_options)
        return DataBasedImage("photo", output.getvalue(), image_type, {"rotation": 90})


def _open(image: DataBasedImage) -> PilImage.Image:
    with PilImage.open(BytesIO(image.data)) as result:
        result.load()
        return result


def _dark_box(image: PilImage.Image) -> tuple[int, int, int, int] | None:
    """Bounds (left, top, right, bottom; right and bottom exclusive) of the picture's dark pixels."""
    return ImageOps.invert(image.convert("L")).point(lambda value: 255 if value > 128 else 0).getbbox()


class TestPaddingImageTransformer(AbstractTest.TestImageTransformer[PaddingImageTransformer]):
    @override
    def create_image_transformer(self, *args, **kwargs) -> PaddingImageTransformer:
        return PaddingImageTransformer(_SIZE, *args, **kwargs)

    def test_unpadded_picture_is_unchanged(self):
        image = _to_image(PilImage.new("RGB", (10, 20), "black"))
        self.assertIs(image, self.image_transformer.transform(image))

    def test_pads_every_side(self):
        self.image_transformer.modify_configuration({"top": 5, "bottom": 5, "left": 10, "right": 10})
        result = self.image_transformer.transform(_to_image(PilImage.new("RGB", _SIZE, "black")))
        self.assertEqual(ImageType.PNG, result.type)
        self.assertEqual("photo", result.identifier)
        self.assertEqual({"rotation": 90}, result.metadata)
        output = _open(result)
        self.assertEqual(_SIZE, output.size)
        self.assertEqual((10, 5, 30, 15), _dark_box(output))
        self.assertEqual((255, 255, 255), output.getpixel((9, 10)))
        self.assertEqual((0, 0, 0), output.getpixel((10, 10)))

    def test_picture_is_centred_in_what_is_left(self):
        # The 40 by 12 pixels left below fit the picture at 24 by 12, halfway across.
        self.image_transformer.modify_configuration({"top": 8})
        output = _open(self.image_transformer.transform(_to_image(PilImage.new("RGB", (80, 40), "black"))))
        self.assertEqual((8, 8, 32, 20), _dark_box(output))

    def test_negative_padding_enlarges_and_crops(self):
        # A dark middle half of the picture, taken to 1.5 times the display's size, then cropped to the display.
        picture = PilImage.new("RGB", (80, 40), "white")
        picture.paste("black", (20, 10, 60, 30))
        self.image_transformer.modify_configuration({"top": -5, "bottom": -5, "left": -10, "right": -10})
        output = _open(self.image_transformer.transform(_to_image(picture)))
        self.assertEqual(_SIZE, output.size)
        left, top, right, bottom = _dark_box(output)
        self.assertEqual((5, 35), (left, right))
        self.assertIn(top, (2, 3))
        self.assertIn(bottom, (17, 18))

    def test_opposite_padding_moves_picture_without_resizing(self):
        # Fitted, the picture spans 15 to 24 across; moved 5 right and 3 up.
        self.image_transformer.modify_configuration({"left": 5, "right": -5, "top": -3, "bottom": 3})
        output = _open(self.image_transformer.transform(_to_image(PilImage.new("RGB", (10, 20), "black"))))
        self.assertEqual(_SIZE, output.size)
        self.assertEqual((20, 0, 30, 17), _dark_box(output))

    def test_space_is_transparent_for_transparent_pictures(self):
        self.image_transformer.modify_configuration({"left": 10, "right": 10})
        output = _open(self.image_transformer.transform(_to_image(PilImage.new("RGBA", _SIZE, (0, 0, 0, 255)))))
        self.assertEqual("RGBA", output.mode)
        self.assertEqual(0, output.getpixel((5, 10))[3])
        self.assertEqual(255, output.getpixel((20, 10))[3])

    def test_applies_orientation_before_padding(self):
        # Stored on its side: upright, it is 10 wide and 20 tall, so fits the height left.
        original = PilImage.new("RGB", (20, 10), "black")
        exif = original.getexif()
        exif[ExifTags.Base.Orientation] = 6
        self.image_transformer.modify_configuration({"left": 10})
        output = _open(self.image_transformer.transform(_to_image(original, ImageType.JPG, exif=exif)))
        self.assertIsNone(output.getexif().get(ExifTags.Base.Orientation))
        self.assertLess(sum(output.getpixel((25, 10))), 30)
        self.assertEqual((255, 255, 255), output.getpixel((15, 10)))
        self.assertEqual((255, 255, 255), output.getpixel((35, 10)))

    def test_limits(self):
        properties = self.image_transformer.configuration_schema["properties"]
        for side, limits in (("top", (-10, 9)), ("bottom", (-10, 9)), ("left", (-20, 19)), ("right", (-20, 19))):
            with self.subTest(side=side):
                self.assertEqual(limits, (properties[side]["minimum"], properties[side]["maximum"]))
        for side, invalid in (
            *(("left", value) for value in (20, -21, 1.5, "1", True, None, float("nan"), float("inf"))),
            ("top", 10),
            ("bottom", -11),
            ("middle", 0),
        ):
            with self.subTest(side=side, value=invalid), self.assertRaises(InvalidConfigurationError):
                self.image_transformer.modify_configuration({side: invalid})
        self.assertEqual(_NO_PADDING, self.image_transformer.configuration)
        self.image_transformer.modify_configuration({"left": 19.0, "right": 19, "top": -10, "bottom": 9})
        self.assertEqual({"top": -10, "bottom": 9, "left": 19, "right": 19}, self.image_transformer.configuration)

    def test_most_padding_leaves_a_pixel(self):
        self.image_transformer.modify_configuration({"top": 9, "bottom": 9, "left": 19, "right": 19})
        output = _open(self.image_transformer.transform(_to_image(PilImage.new("RGB", (10, 10), "black"))))
        self.assertEqual(_SIZE, output.size)
        self.assertEqual((19, 9, 21, 11), _dark_box(output))

    def test_invalid_change_saves_nothing(self):
        with self.assertRaises(InvalidConfigurationError):
            self.image_transformer.modify_configuration({"left": 3, "top": 99})
        self.assertEqual(_NO_PADDING, self.image_transformer.configuration)

    def test_saved_padding_takes_precedence(self):
        store = InMemoryConfigurationStore()
        PaddingImageTransformer(_SIZE, configuration_store=store).modify_configuration({"top": 7, "left": -2})
        transformer = PaddingImageTransformer(_SIZE, top=2, left=3, right=4, configuration_store=store)
        self.assertEqual({"top": 7, "bottom": 0, "left": -2, "right": 0}, transformer.configuration)

    def test_saved_padding_is_kept_within_a_smaller_display(self):
        store = InMemoryConfigurationStore()
        PaddingImageTransformer(_SIZE, configuration_store=store).modify_configuration({"left": 15, "top": -10})
        transformer = PaddingImageTransformer((10, 8), configuration_store=store)
        self.assertEqual({"top": -4, "bottom": 0, "left": 4, "right": 0}, transformer.configuration)

    def test_cache_key_has_display_size(self):
        self.assertNotEqual(self.image_transformer.cache_key, PaddingImageTransformer((41, 20)).cache_key)

    def test_rejects_empty_display(self):
        with self.assertRaises(ValueError):
            PaddingImageTransformer((0, 20))


if __name__ == "__main__":
    unittest.main()
