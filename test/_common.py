from abc import ABCMeta
from collections.abc import Callable
from multiprocessing import get_context
from multiprocessing.connection import Pipe
from typing import Any, override
from uuid import uuid4

import cloudpickle
from flask.testing import FlaskClient
from flask_testing import TestCase

from remote_eink.api.display._common import CONTENT_TYPE_HEADER, ImageTypeToMimeTypes
from remote_eink.app import create_app, destroy_app, get_app_data
from remote_eink.app_data import AppData
from remote_eink.controllers.base import DisplayController
from remote_eink.controllers.simple import SimpleDisplayController
from remote_eink.images import FunctionBasedImage, Image
from remote_eink.storage.image.memory import InMemoryImageStore
from remote_eink.transformers.simple import SimpleImageTransformer
from test.drivers._common import DummyBaseDisplayDriver
from test.storage._common import WHITE_IMAGE


def create_image(**kwargs) -> Image:
    """
    Creates image for testing.
    :param kwargs: keyword arguments to pass to `FunctionBasedImage.__init__`
    :return: created image
    """
    if "image_type" not in kwargs:
        kwargs["image_type"] = WHITE_IMAGE.type
    identifier = str(uuid4())
    return FunctionBasedImage(identifier, lambda: WHITE_IMAGE.data, **kwargs)


def create_dummy_display_controller(
    *, number_of_images: int = 0, number_of_image_transformers: int = 0, **kwargs
) -> DisplayController:
    """
    Creates a dummy display controller.
    :param number_of_images: number of images in the display controller's image store
    :param number_of_image_transformers: number of image transformers to create
    :param kwargs: key-word arguments to pass to `DisplayController`
    :return: the dummy display controller
    """
    if number_of_images != 0 and "image_store" in kwargs:
        raise ValueError("Cannot specify number of images to create in an image store and pass in image store")
    if "image_store" not in kwargs:
        kwargs["image_store"] = InMemoryImageStore(create_image() for _ in range(number_of_images))

    if number_of_image_transformers != 0:
        if "image_transformers" in kwargs:
            raise ValueError(
                "Cannot specify a number of image transformers to be created in addition to passing in "
                "image transformers"
            )
        kwargs["image_transformers"] = [SimpleImageTransformer() for _ in range(number_of_image_transformers)]

    return SimpleDisplayController(driver=DummyBaseDisplayDriver(), **kwargs)


def set_content_type_header(image: Image, headers: dict | None = None):
    """
    Sets content type header for the given image.
    :param image: image to set content type headers for
    :param headers: existing headers to add to (else will create new dict)
    :return: headers
    """
    if headers is None:
        headers = {}
    headers[CONTENT_TYPE_HEADER] = ImageTypeToMimeTypes[image.type]
    return headers


class _BufferedTestClient(FlaskClient):
    @override
    def open(self, *args, **kwargs):
        # Consume each middleware response before the app is destroyed in tearDown.
        kwargs.setdefault("buffered", True)
        return super().open(*args, **kwargs)


class AppTestBase(TestCase, metaclass=ABCMeta):
    """
    Base class for tests against the Flask app.
    """

    @property
    def display_controller(self) -> DisplayController:
        return self._display_controllers[0]

    @property
    def display_controllers(self) -> dict[str, DisplayController]:
        return {x.identifier: x for x in self._display_controllers}

    @property
    def app_data(self) -> AppData:
        return get_app_data(self.app)

    @override
    def setUp(self):
        self._display_controllers.append(self.create_display_controller())

    @override
    def tearDown(self):
        if self._app:
            destroy_app(self._app)

    # Required to satisfy the super class' interface
    @override
    def create_app(self):
        self._display_controllers = []
        self._app = create_app(self._display_controllers)
        self._app.test_client_class = _BufferedTestClient
        return self._app

    def create_display_controller(self, **kwargs):
        display_controller = create_dummy_display_controller(**kwargs)
        get_app_data(self._app).add_display_controller(display_controller)
        self._display_controllers.append(display_controller)
        return display_controller


def run_in_different_process(callable: Callable, *args, **kwargs) -> Any:
    """
    Runs the given callable and arguments/keyword arguments in a different process and return the result.
    :param callable: callable to run
    :return: result from callable (moved over Pipe)
    """
    parent, child = Pipe()

    payload = cloudpickle.dumps((callable, args, kwargs))
    process = get_context("spawn").Process(target=_run_in_child_process, args=(child, payload))
    process.start()
    child.close()
    try:
        if not parent.poll(45):
            raise TimeoutError(f"Timed out waiting for child process: {callable}")
        raised, value = cloudpickle.loads(parent.recv_bytes())
        process.join(timeout=15)
        if process.exitcode != 0:
            raise RuntimeError(
                f"Process exited with non-zero error code {process.exitcode}: {callable}, {args}, {kwargs}"
            )
        if raised:
            raise value
        return value
    finally:
        parent.close()
        if process.is_alive():
            process.terminate()
            process.join(timeout=15)
        process.close()


def _run_in_child_process(connection, payload: bytes):
    """Execute a cloudpickle payload in a fresh interpreter."""
    try:
        callable, args, kwargs = cloudpickle.loads(payload)
        try:
            raised, value = False, callable(*args, **kwargs)
        except Exception as e:
            raised, value = True, e
        connection.send_bytes(cloudpickle.dumps((raised, value)))
    finally:
        connection.close()
