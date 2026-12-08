import pickle
import unittest
from typing import override
from unittest.mock import Mock

from remote_eink.controllers.base import ImageNotFoundError
from remote_eink.controllers.simple import SimpleDisplayController
from remote_eink.images import FunctionBasedImage
from remote_eink.storage.image.base import ImageStore
from remote_eink.storage.image.memory import InMemoryImageStore
from remote_eink.transformers.simple import SimpleImageTransformer
from test.controllers._common import AbstractTest
from test.drivers._common import DummyBaseDisplayDriver
from test.storage._common import WHITE_IMAGE


class TestSimpleDisplayController(AbstractTest.TestDisplayController[SimpleDisplayController]):
    """
    Test for `SimpleDisplayController`.
    """

    @override
    def create_display_controller(
        self, image_store: ImageStore | None = None, *args, **kwargs
    ) -> SimpleDisplayController:
        return SimpleDisplayController(
            DummyBaseDisplayDriver(), image_store if image_store is not None else InMemoryImageStore()
        )

    def test_display_event_does_not_read_the_rendered_image_again(self):
        reader = Mock(return_value=WHITE_IMAGE.data)
        rendered = FunctionBasedImage(WHITE_IMAGE.identifier, reader, WHITE_IMAGE.type)
        self.display_controller.image_transformers.add(SimpleImageTransformer(lambda _: rendered))
        self.display_controller.image_store.add(WHITE_IMAGE)

        self.display_controller.display(WHITE_IMAGE.identifier)

        reader.assert_called_once_with()


class TestImageNotFoundError(unittest.TestCase):
    def test_keeps_its_message_when_sent_between_processes(self):
        # The API gets errors from the display's process by pickling them.
        copy = pickle.loads(pickle.dumps(ImageNotFoundError("photo")))
        self.assertEqual("Image cannot be found: photo", str(copy))
        self.assertEqual("photo", copy.image_id)


# TODO: test `SleepyDisplayController`


if __name__ == "__main__":
    unittest.main()
