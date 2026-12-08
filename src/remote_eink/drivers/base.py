from abc import ABCMeta, abstractmethod
from contextlib import contextmanager
from enum import Enum, auto, unique
from threading import RLock
from typing import override

from remote_eink.events import EventListenerController
from remote_eink.images import Image


class DisplayDriver(metaclass=ABCMeta):
    """
    Device display driver.
    """

    @property
    @abstractmethod
    def sleeping(self) -> bool:
        """
        Get whether the device is sleeping.
        :return: whether the device is sleeping
        """

    @property
    def drawing(self) -> bool:
        """
        Gets whether the device is drawing (or clearing) its display right now, which can take a while (e.g. seconds,
        for e-paper).
        :return: whether the device is drawing (by default, never)
        """
        return False

    @property
    @abstractmethod
    def image(self) -> Image | None:
        """
        Gets the image that the device is displaying.
        :return: the image being display or `None` if no image displayed
        """

    @image.setter
    @abstractmethod
    def image(self, image: Image | None):
        """
        Sets the image that the device is displaying.
        """

    @abstractmethod
    def sleep(self):
        """
        Sleep the device (if possible).
        """

    @abstractmethod
    def wake(self):
        """
        Wake the device.
        """

    def clear(self):
        """
        Clear the displayed image.
        """
        self.display(None)

    def display(self, image: Image | None):
        """
        Display the given image (alternative to `self.image = image`).
        :param image: the image to display
        """
        self.image = image

    def screen_image(self, image: Image) -> Image:
        """
        Gets the image as the device is given it when the given image is displayed (e.g. fitted to the screen and
        reduced to the colours that it can show), without displaying it.
        :param image: image that would be displayed (not modified)
        :return: what the device would be given (by default, the image itself)
        """
        return image


class BaseDisplayDriver(DisplayDriver, metaclass=ABCMeta):
    """
    Base implementation of a display driver.

    Thread safe: one thread at a time uses the device, so subclasses' `_display`, `_clear`, `_sleep` and `_wake` are
    never called concurrently (e.g. by the cycling scheduler, an API request and the sleep timer).
    """

    @property
    @override
    def sleeping(self) -> bool:
        return self._sleeping

    @property
    @override
    def image(self) -> Image | None:
        return self._image

    @image.setter
    @override
    def image(self, image: Image | None):
        with self._lock:
            if self.image != image:
                if self.sleeping:
                    self.wake()
                with self._drawing_on_device():
                    if image is not None:
                        self._display(image.data)
                    else:
                        self._clear()
                self._image = image

    @property
    @override
    def drawing(self) -> bool:
        return self._drawing

    def __init__(self, sleeping: bool = False, image: Image | None = None):
        """
        Constructor.
        :param sleeping: whether the device is currently sleeping.
        :param image: image to display initially
        """
        # Re-entrant, as displaying wakes the device first.
        self._lock = RLock()
        # Read without the lock, so that whether the device is drawing can be seen while it does.
        self._drawing = False
        self._sleeping = sleeping
        self._image = None
        self.image = image

    @override
    def clear(self):
        with self._lock:
            if self.sleeping:
                self.wake()
            with self._drawing_on_device():
                self._clear()
            self._image = None

    @contextmanager
    def _drawing_on_device(self):
        """
        Marks the device as drawing for the duration (call with the lock held).
        """
        self._drawing = True
        try:
            yield
        finally:
            self._drawing = False

    @override
    def sleep(self):
        with self._lock:
            if not self.sleeping:
                self._sleep()
                self._sleeping = True

    @override
    def wake(self):
        with self._lock:
            if self.sleeping:
                self._wake()
                self._sleeping = False

    @abstractmethod
    def _display(self, image_data: bytes):
        """
        Display an image using the given image data.
        :param image_data: data of image to display
        """

    @abstractmethod
    def _clear(self):
        """
        Clears the display.
        """

    @abstractmethod
    def _sleep(self):
        """
        Put the device to sleep.
        """

    @abstractmethod
    def _wake(self):
        """
        Wake the device.
        """


class ListenableDisplayDriver(DisplayDriver):
    """
    Listenable interface composed on a display driver.
    """

    @unique
    class Event(Enum):
        DISPLAY = auto()
        CLEAR = auto()
        SLEEP = auto()
        WAKE = auto()

    @property
    @override
    def sleeping(self) -> bool:
        return self._display_driver.sleeping

    @property
    @override
    def drawing(self) -> bool:
        return self._display_driver.drawing

    @property
    @override
    def image(self) -> Image | None:
        return self._display_driver.image

    @image.setter
    @override
    def image(self, image: Image | None):
        self._display_driver.display(image)
        self.event_listeners.call_listeners(ListenableDisplayDriver.Event.DISPLAY, [image])

    def __init__(self, display_driver: DisplayDriver):
        """
        Constructor.
        :param display_driver: underlying display driver to create listenable interface to
        """
        self._display_driver = display_driver
        self.event_listeners = EventListenerController["ListenableDisplayDriver.Event"]()

    @override
    def screen_image(self, image: Image) -> Image:
        return self._display_driver.screen_image(image)

    @override
    def clear(self):
        self._display_driver.clear()
        self.event_listeners.call_listeners(ListenableDisplayDriver.Event.CLEAR)

    @override
    def sleep(self):
        if not self.sleeping:
            self._display_driver.sleep()
            self.event_listeners.call_listeners(ListenableDisplayDriver.Event.SLEEP)

    @override
    def wake(self):
        if self.sleeping:
            self._display_driver.wake()
            self.event_listeners.call_listeners(ListenableDisplayDriver.Event.WAKE)
