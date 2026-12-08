import pickle
import unittest
from abc import ABCMeta, abstractmethod
from threading import Semaphore
from typing import override

from remote_eink.transformers.base import (
    ImageTransformer,
    InvalidConfigurationError,
    InvalidPositionError,
    ListenableMutableImageTransformer,
)
from remote_eink.transformers.simple import SimpleImageTransformer


class AbstractTest:
    """
    https://stackoverflow.com/questions/4566910/abstract-test-case-using-python-unittest
    """

    class TestImageTransformer[ImageTransformerType: ImageTransformer](unittest.TestCase, metaclass=ABCMeta):
        """
        Tests for `ImageTransformer`.
        """

        @abstractmethod
        def create_image_transformer(self, *args, **kwargs) -> ImageTransformerType:
            """
            Create an image transformer to test.
            :return: the created image transformer
            """

        @override
        def setUp(self):
            super().setUp()
            self.image_transformer: ImageTransformerType = self.create_image_transformer()

        def test_active(self):
            current_active = self.image_transformer.active
            self.image_transformer.active = not current_active
            self.assertNotEqual(current_active, self.image_transformer.active)

        def test_modify_configuration_with_invalid_configuration_parameters(self):
            with self.assertRaises(InvalidConfigurationError):
                self.image_transformer.modify_configuration({"invalid-config-property": True})


class TestListenableImageTransformer(unittest.TestCase):
    """
    Tests for `ListenableImageTransformer`.
    """

    @override
    def setUp(self):
        self.image_transformer = ListenableMutableImageTransformer(SimpleImageTransformer())

    def test_listen_to_active_change(self):
        changed = Semaphore(0)

        def on_change(active: bool):
            nonlocal changed, self
            self.assertTrue(active)
            changed.release()

        self.image_transformer.active = False
        self.image_transformer.event_listeners.add_listener(
            on_change, ListenableMutableImageTransformer.Event.ACTIVATE_STATE
        )
        self.image_transformer.active = True
        self.assertTrue(changed.acquire(timeout=15))


class TestErrors(unittest.TestCase):
    def test_errors_keep_their_message_when_sent_between_processes(self):
        # The API gets errors from the display's process by pickling them.
        for error in (
            InvalidConfigurationError({"strength": 5.5}, "strength must be from 0 to 1"),
            InvalidConfigurationError({"a": 1}),
            InvalidPositionError(7),
        ):
            with self.subTest(error=error):
                copy = pickle.loads(pickle.dumps(error))
                self.assertIs(type(error), type(copy))
                self.assertEqual(str(error), str(copy))
                self.assertEqual(error.args, copy.args)
