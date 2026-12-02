from abc import ABCMeta, abstractmethod
from enum import Enum, auto, unique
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


class BaseDisplayDriver(DisplayDriver, metaclass=ABCMeta):
    """
    Base implementation of a display driver.

    Not thread safe.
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
        if self.image != image:
            if self.sleeping:
                self.wake()
            if image is not None:
                self._display(image.data)
            else:
                self._clear()
            self._image = image

    def __init__(self, sleeping: bool = False, image: Image | None = None):
        """
        Constructor.
        :param sleeping: whether the device is currently sleeping.
        :param image: image to display initially
        """
        self._sleeping = sleeping
        self._image = None
        self.image = image

    @override
    def clear(self):
        if self.sleeping:
            self.wake()
        self._clear()
        self._image = None

    @override
    def sleep(self):
        if not self.sleeping:
            self._sleep()
            self._sleeping = True

    @override
    def wake(self):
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
