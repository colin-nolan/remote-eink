from abc import ABCMeta, abstractmethod
from enum import Enum, auto, unique
from threading import TIMEOUT_MAX, Lock, Timer
from time import monotonic
from typing import Any, override

from loguru import logger

from remote_eink.drivers.base import DisplayDriver, ListenableDisplayDriver
from remote_eink.events import EventListenerController
from remote_eink.images import Image
from remote_eink.storage.configuration import ConfigurationStore, InMemoryConfigurationStore
from remote_eink.storage.image.base import ImageStore
from remote_eink.transformers import ImageTransformerSequence
from remote_eink.transformers.base import InvalidConfigurationError


class ImageNotFoundError(ValueError):
    """
    Raised when an image cannot be found when expected.
    """

    def __init__(self, image_id: str):
        super().__init__(f"Image cannot be found: {image_id}")
        self.image_id = image_id

    @override
    def __reduce__(self):
        # Rebuild from the ID (not the message) when sent between processes.
        return type(self), (self.image_id,)


class DisplayController(metaclass=ABCMeta):
    """
    Display controller.
    """

    @property
    @abstractmethod
    def friendly_type_name(self) -> str:
        """
        Gets the friendly name of the display controller type.
        :return: name of display controller type
        """

    @property
    @abstractmethod
    def identifier(self) -> str:
        """
        Unique identifier of the display controller.
        :return: display controller's unique identifier
        """

    @property
    @abstractmethod
    def current_image(self) -> Image | None:
        """
        Image currently been displayed on the display.
        :return: displayed image or `None` if no image is being displayed. Image will not have any transforms applied
                 (see `apply_image_transforms`)
        """

    @property
    @abstractmethod
    def driver(self) -> DisplayDriver:
        """
        Underlying display device driver.
        :return: display device driver
        """

    @property
    @abstractmethod
    def image_store(self) -> ImageStore:
        """
        Displays image storage
        :return: image storage
        """

    @property
    @abstractmethod
    def image_transformers(self) -> ImageTransformerSequence:
        """
        Sequence of image transformers that will be applied to the image before it is given to the device driver for
        display.
        :return: sequence of image transformers (first in sequence is applied first)
        """

    @property
    def configuration(self) -> dict[str, Any]:
        """
        Controller's settings in a JSON (or similar) serialisable form. The content is specific to the type of
        controller: controllers without settings have an empty configuration.
        :return: controller's configuration
        """
        return {}

    def modify_configuration(self, configuration: dict[str, Any]):
        """
        Modifies the current configuration using the given configuration. Only the given settings are changed. The
        change is all-or-nothing: if the configuration is invalid, no setting is changed.
        :param configuration: configuration in the same form as available through the `configuration` property
        :raises InvalidConfigurationError: raised if the configuration is invalid
        """
        if len(configuration) > 0:
            raise InvalidConfigurationError(configuration, f"unknown properties: {sorted(configuration)}")

    @abstractmethod
    def display(self, image_id: str):
        """
        Displays the image with the given ID.
        :param image_id: ID of stored image
        :raises ImageNotFoundError: iof an image with the given ID is not found in the image store
        """

    @abstractmethod
    def redraw(self):
        """
        Redraws the image currently on the display, re-applying the image transformers (e.g. after their configuration
        has changed). Does nothing if no image is displayed.
        """

    @abstractmethod
    def clear(self):
        """
        Clears the display.
        """

    @abstractmethod
    def apply_image_transforms(self, image: Image) -> Image:
        """
        Apply image transforms (defined by the image transformers sequence) to the given image.
        :param image: image to apply transforms (not modified)
        :return: new, transformed image
        """

    def screen_image(self, image_id: str) -> Image:
        """
        Gets what the display device would be given were the image with the given ID displayed now: the image with the
        image transforms applied, as the driver gives it to the device (see `DisplayDriver.screen_image`). Nothing is
        displayed.
        :param image_id: ID of stored image
        :return: image the device would be given
        :raises ImageNotFoundError: if an image with the given ID is not found in the image store
        """
        image = self.image_store.get(image_id)
        if image is None:
            raise ImageNotFoundError(image_id)
        return self.driver.screen_image(self.apply_image_transforms(image))


# TODO: why is this abstract but listenable storage is not?
class ListenableDisplayController(DisplayController, metaclass=ABCMeta):
    """
    Display controller with listenable events.
    """

    @unique
    class Event(Enum):
        DISPLAY_CHANGE = auto()

    @property
    @abstractmethod
    @override
    def driver(self) -> ListenableDisplayDriver:
        """
        See `DisplayController.driver`.
        :return: see `DisplayController.driver`.
        """

    @property
    @abstractmethod
    def event_listeners(self) -> EventListenerController[ListenableDisplayController.Event]:
        """
        Gets event listener controller.
        :return: event listener controller
        """


class SleepyDisplayController(ListenableDisplayController):
    """
    Listenable display controller that sleeps the display driver a period of time after the display is updated.

    Once started, the device is always put to sleep in the end, whatever happens: the time counts from the last change
    to the display, the device being woken, or the start; a sleep that fails is tried again; and the device is checked
    again periodically after that, so that one left awake by anything else (e.g. a change to the display that failed
    part way) is put back to sleep.

    Adds `sleep_after_seconds` to the wrapped controller's configuration.
    """

    # Longest time between checks that the device is asleep, once it has been idle long enough to sleep.
    RECHECK_SECONDS = 60.0
    _SLEEP_AFTER_SECONDS = "sleep_after_seconds"

    @property
    def sleep_after_seconds(self) -> float:
        """
        Number of seconds that the display must be idle for before the device is put to sleep.
        """
        return self.configuration_store[self._SLEEP_AFTER_SECONDS]

    @sleep_after_seconds.setter
    def sleep_after_seconds(self, seconds: float):
        """
        Sets the idle time before sleeping, counted from the last activity (so the device sleeps straight away if it has
        already been idle for longer).
        :raises ValueError: if not a positive number of seconds that a timer can wait for
        """
        self._validate_sleep_after_seconds(seconds)
        self.configuration_store[self._SLEEP_AFTER_SECONDS] = seconds
        idle = monotonic() - self._last_activity
        self._schedule_check(max(0.0, seconds - idle))

    @property
    def display_controller(self) -> ListenableDisplayController:
        return self._display_controller

    @property
    @override
    def friendly_type_name(self) -> str:
        return f"Sleepy{self._display_controller.friendly_type_name}"

    @property
    @override
    def identifier(self) -> str:
        return self._display_controller.identifier

    @property
    @override
    def current_image(self) -> Image | None:
        return self._display_controller.current_image

    @property
    @override
    def driver(self) -> ListenableDisplayDriver:
        return self._display_controller.driver

    @property
    @override
    def image_store(self) -> ImageStore:
        return self._display_controller.image_store

    @property
    @override
    def image_transformers(self) -> ImageTransformerSequence:
        return self._display_controller.image_transformers

    @property
    @override
    def event_listeners(self) -> EventListenerController[ListenableDisplayController.Event]:
        return self._display_controller.event_listeners

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return {**self._display_controller.configuration, self._SLEEP_AFTER_SECONDS: self.sleep_after_seconds}

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        own = self._SLEEP_AFTER_SECONDS in configuration
        if own:
            try:
                self._validate_sleep_after_seconds(configuration[self._SLEEP_AFTER_SECONDS])
            except ValueError as e:
                raise InvalidConfigurationError(configuration, f": {e}") from e
        # Validates (and rejects, without changing anything) the rest before changing any of it.
        self._display_controller.modify_configuration(
            {key: value for key, value in configuration.items() if key != self._SLEEP_AFTER_SECONDS}
        )
        if own:
            self.sleep_after_seconds = configuration[self._SLEEP_AFTER_SECONDS]

    @override
    def display(self, image_id: str):
        self._display_controller.display(image_id)

    @override
    def redraw(self):
        self._display_controller.redraw()

    @override
    def clear(self):
        self._display_controller.clear()

    @override
    def apply_image_transforms(self, image: Image) -> Image:
        return self._display_controller.apply_image_transforms(image)

    def __init__(
        self,
        display_controller: ListenableDisplayController,
        sleep_after_seconds: float = 300,
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param display_controller: the listenable display controller to wrap
        :param sleep_after_seconds: the number of seconds after the display changes to sleep the device, when no saved
                                    value exists
        :param configuration_store: display settings store; a saved value takes precedence over the constructor default
        :raises ValueError: if the sleep time is not a positive number of seconds that a timer can wait for
        """
        self._display_controller = display_controller
        self.configuration_store = (
            configuration_store if configuration_store is not None else InMemoryConfigurationStore()
        )
        if self._SLEEP_AFTER_SECONDS not in self.configuration_store:
            self._validate_sleep_after_seconds(sleep_after_seconds)
            self.configuration_store[self._SLEEP_AFTER_SECONDS] = sleep_after_seconds

        self.started = False
        self._sleep_timer: Timer | None = None
        self._timer_lock = Lock()
        self._last_activity = monotonic()

        self.event_listeners.add_listener(self._on_activity, ListenableDisplayController.Event.DISPLAY_CHANGE)
        # e.g. woken through the API, without the display changing.
        self.driver.event_listeners.add_listener(self._on_activity, ListenableDisplayDriver.Event.WAKE)

    def start(self):
        """
        Starts putting the device to sleep: first after the sleep time from now (e.g. if nothing is ever displayed).
        """
        with self._timer_lock:
            self.started = True
        self._on_activity()

    def stop(self):
        with self._timer_lock:
            self.started = False
            if self._sleep_timer is not None:
                self._sleep_timer.cancel()
                self._sleep_timer = None

    @property
    def _recheck_seconds(self) -> float:
        return min(self.sleep_after_seconds, self.RECHECK_SECONDS)

    @staticmethod
    def _validate_sleep_after_seconds(seconds: object):
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 0 < seconds <= TIMEOUT_MAX:
            raise ValueError("Sleep time must be a positive number of seconds")

    def _on_activity(self):
        self._last_activity = monotonic()
        self._schedule_check(self.sleep_after_seconds)

    def _schedule_check(self, delay: float):
        with self._timer_lock:
            if not self.started:
                return
            if self._sleep_timer is not None:
                self._sleep_timer.cancel()
            self._sleep_timer = Timer(delay, self._check)
            # Don't keep the process alive for it.
            self._sleep_timer.daemon = True
            self._sleep_timer.start()

    def _check(self):
        """
        Puts the device to sleep if it has been idle for the sleep time, then checks again later.
        """
        sleep_after_seconds = self.sleep_after_seconds
        idle = monotonic() - self._last_activity
        if idle < sleep_after_seconds:
            # Something happened (or the sleep time changed) since this check was scheduled.
            self._schedule_check(sleep_after_seconds - idle)
            return
        driver = self.driver
        # One that is drawing is not idle (the draw is checked again once it has finished).
        if not driver.sleeping and not driver.drawing:
            try:
                driver.sleep()
            except Exception as error:
                logger.warning(
                    "Could not put display {} to sleep (will try again in {:g}s): {}",
                    self.identifier,
                    self._recheck_seconds,
                    error,
                )
        # Keep checking: the device may be woken without the display changing (e.g. by a change that failed), and a
        # sleep that failed needs trying again.
        self._schedule_check(self._recheck_seconds)
