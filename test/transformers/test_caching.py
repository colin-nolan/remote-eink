import os
import pickle
import unittest
from io import BytesIO
from tempfile import TemporaryDirectory
from typing import override
from unittest.mock import Mock, patch

from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, FunctionBasedImage, Image, ImageType
from remote_eink.transformers.base import WrappingImageTransformer
from remote_eink.transformers.caching import CachingImageTransformer
from remote_eink.transformers.resize import ResizeImageTransformer
from remote_eink.transformers.rotate import RotateImageTransformer
from remote_eink.transformers.simple import SimpleImageTransformer
from test.storage._common import WHITE_IMAGE
from test.transformers.test_base import AbstractTest


def _inverted(image: Image) -> Image:
    return DataBasedImage(image.identifier, bytes(255 - byte for byte in image.data), ImageType.PNG, {"inverted": 1})


class TestWrappingImageTransformer(AbstractTest.TestImageTransformer[WrappingImageTransformer]):
    @override
    def create_image_transformer(self, *args, **kwargs) -> WrappingImageTransformer:
        return WrappingImageTransformer(
            SimpleImageTransformer(_inverted, configuration={"a": 1}, description="Inverts", identifier="invert")
        )

    def test_delegates_to_wrapped_transformer(self):
        wrapped = self.image_transformer.image_transformer
        self.assertEqual("invert", self.image_transformer.identifier)
        self.assertEqual("Inverts", self.image_transformer.description)
        self.assertEqual({"a": 1}, self.image_transformer.configuration)
        self.assertEqual({}, self.image_transformer.configuration_schema)
        self.assertEqual(wrapped, self.image_transformer)
        self.assertEqual(_inverted(WHITE_IMAGE), self.image_transformer.transform(WHITE_IMAGE))

        self.image_transformer.modify_configuration({"b": 2})
        self.image_transformer.active = False
        self.assertEqual({"b": 2}, wrapped.configuration)
        self.assertFalse(wrapped.active)


class TestCachingImageTransformer(AbstractTest.TestImageTransformer[CachingImageTransformer]):
    @override
    def setUp(self):
        self._temporary_directory = TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        self.directory = self._temporary_directory.name
        self.transform_function = Mock(side_effect=_inverted)
        super().setUp()

    @override
    def create_image_transformer(self, *args, **kwargs) -> CachingImageTransformer:
        wrapped = SimpleImageTransformer(
            self.transform_function, configuration={"a": 1}, description="Inverts", identifier="invert"
        )
        return CachingImageTransformer(wrapped, self.directory, **kwargs)

    def test_delegates_to_wrapped_transformer(self):
        self.assertEqual("invert", self.image_transformer.identifier)
        self.assertEqual("Inverts", self.image_transformer.description)
        self.assertEqual({"a": 1}, self.image_transformer.configuration)

    def test_result_matches_wrapped_transformer(self):
        expected = _inverted(WHITE_IMAGE)
        self.assertEqual(expected, self.image_transformer.transform(WHITE_IMAGE))
        self.assertEqual(expected, self.image_transformer.transform(WHITE_IMAGE))

    def test_reuses_result(self):
        self.image_transformer.transform(WHITE_IMAGE)
        self.image_transformer.transform(WHITE_IMAGE)
        self.transform_function.assert_called_once()

    def test_reuses_result_across_instances(self):
        self.image_transformer.transform(WHITE_IMAGE)
        result = self.create_image_transformer().transform(WHITE_IMAGE)
        self.transform_function.assert_called_once()
        self.assertEqual(_inverted(WHITE_IMAGE), result)

    def test_reads_image_data_once(self):
        reader = Mock(return_value=WHITE_IMAGE.data)
        image = FunctionBasedImage(WHITE_IMAGE.identifier, reader, WHITE_IMAGE.type)
        self.image_transformer.transform(image)
        reader.assert_called_once_with()

    def test_does_not_reuse_result_for_different_image(self):
        changes = {
            "identifier": DataBasedImage("other", WHITE_IMAGE.data, WHITE_IMAGE.type),
            "data": DataBasedImage(WHITE_IMAGE.identifier, WHITE_IMAGE.data + b"\0", WHITE_IMAGE.type),
            "type": DataBasedImage(WHITE_IMAGE.identifier, WHITE_IMAGE.data, ImageType.PNG),
            "metadata": DataBasedImage(WHITE_IMAGE.identifier, WHITE_IMAGE.data, WHITE_IMAGE.type, {"rotation": 90}),
        }
        self.image_transformer.transform(WHITE_IMAGE)
        for change, image in changes.items():
            with self.subTest(change=change):
                calls = self.transform_function.call_count
                self.assertEqual(_inverted(image), self.image_transformer.transform(image))
                self.assertEqual(calls + 1, self.transform_function.call_count)

    def test_does_not_reuse_result_after_configuration_change(self):
        self.image_transformer.transform(WHITE_IMAGE)
        self.image_transformer.modify_configuration({"a": 2})
        self.image_transformer.transform(WHITE_IMAGE)
        self.assertEqual(2, self.transform_function.call_count)

    def test_does_not_reuse_result_from_other_version(self):
        self.image_transformer.transform(WHITE_IMAGE)
        self.create_image_transformer(version="2").transform(WHITE_IMAGE)
        self.assertEqual(2, self.transform_function.call_count)

    def test_does_not_reuse_result_for_other_cache_key(self):
        # Some transformers keep settings out of their configuration and description (e.g. the size to resize to).
        with BytesIO() as output:
            PilImage.new("RGB", (100, 50), "red").save(output, "PNG")
            image = DataBasedImage("photo", output.getvalue(), ImageType.PNG)

        CachingImageTransformer(ResizeImageTransformer(40), self.directory).transform(image)
        resized = CachingImageTransformer(ResizeImageTransformer(20), self.directory).transform(image)

        with PilImage.open(BytesIO(resized.data)) as result:
            self.assertEqual((20, 10), result.size)

    def test_lazily_transformed_result_is_cached(self):
        with BytesIO() as output:
            PilImage.new("RGB", (40, 20), "red").save(output, "PNG")
            image = DataBasedImage("photo", output.getvalue(), ImageType.PNG, {"rotation": 0})
        rotate = RotateImageTransformer(angle=90)
        lazy = rotate.transform(image)
        expected = DataBasedImage(lazy.identifier, lazy.data, lazy.type, lazy.metadata)

        caching = CachingImageTransformer(rotate, self.directory)
        self.assertEqual(expected, caching.transform(image))
        with patch.object(RotateImageTransformer, "rotate", side_effect=AssertionError("not cached")):
            self.assertEqual(expected, CachingImageTransformer(rotate, self.directory).transform(image))

    def test_unreadable_entry_is_replaced(self):
        self.image_transformer.transform(WHITE_IMAGE)
        (entry,) = self.image_transformer.directory.glob("*.cache")
        entry.write_bytes(b"not a cache entry")

        self.assertEqual(_inverted(WHITE_IMAGE), self.image_transformer.transform(WHITE_IMAGE))
        self.assertEqual(_inverted(WHITE_IMAGE), self.image_transformer.transform(WHITE_IMAGE))
        self.assertEqual(2, self.transform_function.call_count)

    def test_transforms_when_cache_cannot_be_written(self):
        with patch("remote_eink.transformers.caching.NamedTemporaryFile", side_effect=OSError("disk full")):
            self.assertEqual(_inverted(WHITE_IMAGE), self.image_transformer.transform(WHITE_IMAGE))
        self.assertEqual([], list(self.image_transformer.directory.iterdir()))

    def test_removes_least_recently_used_when_too_large(self):
        # Images whose entries are the same size.
        images = [DataBasedImage(str(i), WHITE_IMAGE.data, WHITE_IMAGE.type) for i in range(3)]
        self.image_transformer.transform(images[0])
        (entry,) = self.image_transformer.directory.glob("*.cache")
        transformer = self.create_image_transformer(max_bytes=entry.stat().st_size * 2)
        transformer.transform(images[1])
        self._age_entries(transformer, 20)

        transformer.transform(images[0])  # Used again, so now the most recently used
        transformer.transform(images[2])  # Over the limit: the entry for image 1 is removed

        self.assertEqual(2, len(list(transformer.directory.glob("*.cache"))))
        calls = self.transform_function.call_count
        transformer.transform(images[0])
        transformer.transform(images[2])
        self.assertEqual(calls, self.transform_function.call_count)
        transformer.transform(images[1])
        self.assertEqual(calls + 1, self.transform_function.call_count)

    def test_clear(self):
        self.image_transformer.transform(WHITE_IMAGE)
        self.image_transformer.clear()
        self.assertEqual([], list(self.image_transformer.directory.iterdir()))
        self.image_transformer.transform(WHITE_IMAGE)
        self.assertEqual(2, self.transform_function.call_count)

    def test_can_be_pickled(self):
        # The API gets transformers from the display's process by pickling them.
        wrapped = SimpleImageTransformer(_inverted, configuration={"a": 1}, identifier="invert")
        transformer = CachingImageTransformer(wrapped, self.directory, max_bytes=10**6)
        transformer.transform(WHITE_IMAGE)

        copy = pickle.loads(pickle.dumps(transformer))

        self.assertEqual(transformer, copy)
        self.assertEqual(transformer.directory, copy.directory)
        self.assertEqual(_inverted(WHITE_IMAGE), copy.transform(WHITE_IMAGE))

    def test_rejects_negative_maximum_size(self):
        with self.assertRaises(ValueError):
            self.create_image_transformer(max_bytes=-1)

    @staticmethod
    def _age_entries(transformer: CachingImageTransformer, seconds: float):
        # File times can be too coarse to order entries written in quick succession.
        for path in transformer.directory.glob("*.cache"):
            modified = path.stat().st_mtime - seconds
            os.utime(path, (modified, modified))


if __name__ == "__main__":
    unittest.main()
