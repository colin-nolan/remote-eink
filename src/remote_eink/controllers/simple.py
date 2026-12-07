from collections.abc import Sequence
from time import monotonic
from typing import override
from uuid import uuid4

from loguru import logger

from remote_eink.controllers.base import ImageNotFoundError, ListenableDisplayController
from remote_eink.drivers.base import DisplayDriver, ListenableDisplayDriver
from remote_eink.events import EventListenerController
from remote_eink.images import Image
from remote_eink.storage.image.base import ImageStore, ListenableImageStore
from remote_eink.transformers import DEFAULT_TRANSFORMERS, ImageTransformer, ImageTransformerSequence
from remote_eink.transformers.sequence import SimpleImageTransformerSequence


class SimpleDisplayController(ListenableDisplayController):
    """
    Simple display controller.
    """

    @property
    @override
    def friendly_type_name(self) -> str:
        return "Simple"

    @property
    @override
    def identifier(self) -> str:
        return self._identifier

    @property
    @override
    def current_image(self) -> Image | None:
        # The reason why we don't return `self._driver.image` is that the device may be displaying a transformation of
        # the image
        return self._current_image

    @property
    @override
    def driver(self) -> ListenableDisplayDriver:
        return self._driver

    @property
    @override
    def image_store(self) -> ListenableImageStore:
        return self._image_store

    @property
    @override
    def image_transformers(self) -> ImageTransformerSequence:
        return self._image_transformers

    @property
    @override
    def event_listeners(self) -> EventListenerController[ListenableDisplayController.Event]:
        return self._event_listeners

    def __init__(
        self,
        driver: DisplayDriver,
        image_store: ImageStore,
        identifier: str | None = None,
        image_transformers: Sequence[ImageTransformer] = DEFAULT_TRANSFORMERS,
    ):
        """
        Constructor.
        :param driver: display driver
        :param image_store: image store
        :param identifier: driver identifier
        :param image_transformers: image display transformers
        """
        self._identifier = identifier if identifier is not None else str(uuid4())
        self._driver = ListenableDisplayDriver(driver)
        self._current_image = None
        self._image_store = ListenableImageStore(image_store)
        self._image_transformers = SimpleImageTransformerSequence(image_transformers)

        self._display_requested = False
        self._event_listeners = EventListenerController[ListenableDisplayController.Event]()
        self._image_store.event_listeners.add_listener(self._on_remove_image, ListenableImageStore.Event.REMOVE)
        self._image_store.event_listeners.add_listener(self._on_update_image, ListenableImageStore.Event.UPDATE)
        self._driver.event_listeners.add_listener(self._on_clear, ListenableDisplayDriver.Event.CLEAR)
        self._driver.event_listeners.add_listener(self._on_display, ListenableDisplayDriver.Event.DISPLAY)

    @override
    def display(self, image_id: str):
        image = self.image_store.get(image_id)
        if image is None:
            raise ImageNotFoundError(image_id)
        if image != self.current_image:
            started = monotonic()
            self._draw(image)
            logger.info("Display {} updated to image {} in {:.1f}s", self.identifier, image_id, monotonic() - started)

    @override
    def redraw(self):
        if self.current_image is None:
            return
        # Use the stored version, in case the image has changed since it was displayed
        image = self.image_store.get(self.current_image.identifier) or self.current_image
        started = monotonic()
        self._draw(image)
        logger.info(
            "Display {} redrawn with image {} in {:.1f}s", self.identifier, image.identifier, monotonic() - started
        )

    def _draw(self, image: Image):
        """
        Transforms the given image and sends it to the display.
        :param image: image to draw
        """
        transformed_image = self.apply_image_transforms(image)
        self._display_requested = True
        try:
            self.driver.display(transformed_image)
        finally:
            self._display_requested = False
        self._current_image = image

    @override
    def clear(self):
        self.driver.clear()

    @override
    def apply_image_transforms(self, image: Image) -> Image:
        for transformer in self.image_transformers:
            if transformer.active:
                image = transformer.transform(image)
        return image

    def _on_remove_image(self, image_id: str):
        """
        Handler for when an image has been removed from the image store.
        :param image_id: ID of the image that has been removed
        """
        if self.current_image and self.current_image.identifier == image_id:
            self.driver.clear()

    def _on_update_image(self, image_id: str):
        """
        Handler for when an image's metadata has been updated in the image store.

        Redraws the image if it is on the display, as its metadata may change how it is shown (e.g. rotation).
        :param image_id: ID of the image that has been updated
        """
        if self.current_image and self.current_image.identifier == image_id:
            self.display(image_id)

    def _on_clear(self):
        """
        Handler for when the display is cleared via the driver.
        """
        assert self.driver.image is None
        self._current_image = None
        self.event_listeners.call_listeners(ListenableDisplayController.Event.DISPLAY_CHANGE)

    def _on_display(self, image: Image):
        """
        Handler for when an image is displayed via the driver.
        :param image: the image that has been displayed
        """
        assert self.driver.image == image
        if not self._display_requested:
            # Driver has been used directly to update - cope with it
            if self.image_store.get(image.identifier) is None:
                self.image_store.add(image)
            self._current_image = image
        self.event_listeners.call_listeners(ListenableDisplayController.Event.DISPLAY_CHANGE)
