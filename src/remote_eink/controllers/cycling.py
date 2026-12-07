import contextlib
import random
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any, cast, override

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers import SchedulerNotRunningError
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import STATE_RUNNING, STATE_STOPPED
from apscheduler.triggers.interval import IntervalTrigger

from remote_eink.controllers.simple import SimpleDisplayController
from remote_eink.drivers.base import DisplayDriver
from remote_eink.images import Image
from remote_eink.storage.configuration import ConfigurationStore, InMemoryConfigurationStore
from remote_eink.storage.image.base import ImageStore, ListenableImageStore
from remote_eink.transformers import DEFAULT_TRANSFORMERS, ImageTransformer
from remote_eink.transformers.base import InvalidConfigurationError


class CyclableDisplayController(SimpleDisplayController):
    """
    Display controller that can cycle through the image that it displays.
    """

    @property
    @override
    def friendly_type_name(self) -> str:
        return "Cyclable"

    def __init__(
        self,
        driver: DisplayDriver,
        image_store: ImageStore,
        identifier: str | None = None,
        image_transformers: Sequence[ImageTransformer] = DEFAULT_TRANSFORMERS,
    ):
        """
        Constructor.
        :param driver: `BaseDisplayController.__init__`
        :param image_store: `BaseDisplayController.__init__`
        :param identifier: `BaseDisplayController.__init__`
        :param image_transformers: `BaseDisplayController.__init__`
        """
        super().__init__(driver, image_store, identifier, image_transformers)
        self._image_queue = []
        # Note: the superclass converts the image store to a `ListenableImageStore`
        self.image_store.event_listeners.add_listener(
            lambda image: self._add_to_queue(image.identifier), ListenableImageStore.Event.ADD
        )
        for image in self.image_store.list():
            self._add_to_queue(image.identifier)

    def display_next_image(self) -> Image | None:
        """
        Displays the next image in the image queue.
        :return: image displayed or `None` if no images to display
        """
        if len(self._image_queue) == 0:
            self.driver.clear()
            return None

        image_id = self._image_queue.pop(0)
        image = self.image_store.get(image_id)
        if image is None:
            return self.display_next_image()
        self._image_queue.append(image_id)

        if len(self._image_queue) == 1:
            if self.current_image == image_id:
                return self.current_image
        elif self.current_image and image_id == self.current_image.identifier:
            return self.display_next_image()

        self.display(image_id)
        return image

    def _add_to_queue(self, image_id: str):
        """
        Adds the image with the given ID to the queue.
        :param image_id: ID of the image to add to the queue
        """
        self._image_queue.append(image_id)

    @override
    def _on_remove_image(self, image_id: str):
        """
        Called when the image with the given ID is removed.
        :param image_id: ID of the image that was removed
        """
        if self.current_image and self.current_image.identifier == image_id:
            self.display_next_image()


class AutoCyclingDisplayController(CyclableDisplayController):
    """
    Display controller that auto cycles through images.
    """

    DEFAULT_SECONDS_BETWEEN_CYCLE = float(60 * 60)
    _CYCLING_JOB_ID = "cycle-images"
    # Settings in the order that they are applied: cycling is enabled last so that it starts with the new interval
    _CONFIGURATION_VALIDATORS: dict[str, Callable[[AutoCyclingDisplayController, Any], object]] = {
        "cycle_image_after_seconds": lambda self, value: self._interval_trigger(value),
        "cycle_images_randomly": lambda self, value: self._require_bool("cycle_images_randomly", value),
        "cycle_images": lambda self, value: self._require_bool("cycle_images", value),
    }

    @property
    def cycle_images(self) -> bool:
        return self._scheduler.state == STATE_RUNNING

    @cycle_images.setter
    def cycle_images(self, enabled: bool):
        self._require_bool("cycle_images", enabled)
        if enabled:
            self.start()
        else:
            self.configuration_store["cycle_images"] = False
            self.stop()

    @property
    def cycle_images_randomly(self) -> bool:
        return self.configuration_store["cycle_images_randomly"]

    @cycle_images_randomly.setter
    def cycle_images_randomly(self, randomly: bool):
        self._require_bool("cycle_images_randomly", randomly)
        self.configuration_store["cycle_images_randomly"] = randomly

    @property
    def cycle_image_after_seconds(self) -> float:
        return self.configuration_store["cycle_image_after_seconds"]

    @cycle_image_after_seconds.setter
    def cycle_image_after_seconds(self, seconds: float):
        """Update the interval, restarting the countdown only if cycling is enabled."""
        trigger = self._interval_trigger(seconds)
        self.configuration_store["cycle_image_after_seconds"] = seconds
        if self.cycle_images:
            self._scheduler.reschedule_job(self._CYCLING_JOB_ID, trigger=trigger)

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return {
            **super().configuration,
            "cycle_images": self.cycle_images,
            "cycle_images_randomly": self.cycle_images_randomly,
            "cycle_image_after_seconds": self.cycle_image_after_seconds,
        }

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        own = {key: configuration[key] for key in self._CONFIGURATION_VALIDATORS if key in configuration}
        # Validate everything before changing anything. The superclass rejects (without changing anything) any
        # settings that are not this controller's own.
        try:
            for key, value in own.items():
                self._CONFIGURATION_VALIDATORS[key](self, value)
        except ValueError as e:
            raise InvalidConfigurationError(configuration, f": {e}") from e
        super().modify_configuration({key: value for key, value in configuration.items() if key not in own})
        # Enable cycling last so that it starts with the new interval
        for key in self._CONFIGURATION_VALIDATORS:
            if key in own:
                setattr(self, key, own[key])

    def _interval_trigger(self, seconds: float) -> IntervalTrigger:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ValueError("Cycle interval must be a positive number of seconds")
        try:
            # APScheduler accepts fractional seconds despite its integer type annotation.
            return IntervalTrigger(seconds=cast(int, seconds), timezone=self._scheduler.timezone)
        except (ValueError, OverflowError) as error:
            raise ValueError("Cycle interval is outside the supported range") from error

    @staticmethod
    def _require_bool(name: str, value: object):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a boolean")

    @property
    @override
    def friendly_type_name(self) -> str:
        return "AutoCycling"

    def __init__(
        self,
        driver: DisplayDriver,
        image_store: ImageStore,
        identifier: str | None = None,
        image_transformers: Sequence[ImageTransformer] = DEFAULT_TRANSFORMERS,
        cycle_image_after_seconds: float = DEFAULT_SECONDS_BETWEEN_CYCLE,
        *,
        configuration_store: ConfigurationStore | None = None,
        cycle_images: bool = False,
    ):
        """
        Constructor.
        :param driver: see `CyclableDisplayController.__init__`
        :param image_store: see `CyclableDisplayController.__init__`
        :param identifier: see `CyclableDisplayController.__init__`
        :param image_transformers: see `CyclableDisplayController.__init__`
        :param cycle_image_after_seconds: the number of seconds before cycling on to the next image
        :param configuration_store: display settings store; saved values take precedence over constructor defaults
        :param cycle_images: whether to enable cycling when no saved preference exists
        """
        super().__init__(driver, image_store, identifier, image_transformers)
        self.configuration_store = (
            configuration_store if configuration_store is not None else InMemoryConfigurationStore()
        )
        self._scheduler = BackgroundScheduler()
        self.cycle_image_after_seconds = self.configuration_store.get(
            "cycle_image_after_seconds", cycle_image_after_seconds
        )
        self.cycle_images_randomly = self.configuration_store.get("cycle_images_randomly", False)
        self.cycle_images = self.configuration_store.get("cycle_images", cycle_images)

    @override
    def display_next_image(self) -> Image | None:
        if not self.cycle_images_randomly:
            return super().display_next_image()
        images = self.image_store.list()
        if not images:
            self.driver.clear()
            return None
        if len(images) > 1 and self.current_image is not None:
            images = [image for image in images if image.identifier != self.current_image.identifier]
        image = random.choice(images)
        self.display(image.identifier)
        return image

    def start(self):
        self.configuration_store["cycle_images"] = True
        if self._scheduler.state != STATE_RUNNING:
            self._scheduler.add_job(
                self._cycle, "interval", seconds=self.cycle_image_after_seconds, id=self._CYCLING_JOB_ID
            )
            if self._scheduler.state == STATE_STOPPED:
                self._scheduler.start()
            else:
                self._scheduler.resume()

    def _cycle(self):
        """
        Moves on to the next image, then schedules the move after it for an interval from now.

        Changing an e-paper display can take longer than the interval. Timing the interval from when the change
        finished means each image is shown for the whole interval, and the scheduler does not skip (and warn about)
        runs that come due while a change is still in progress.
        """
        # A job removed by `stop` (or replaced by a later `start`) while running is not found: leave it be.
        with contextlib.suppress(JobLookupError):
            self._scheduler.pause_job(self._CYCLING_JOB_ID)
        try:
            self.display_next_image()
        finally:
            next_run_time = datetime.now(self._scheduler.timezone) + timedelta(seconds=self.cycle_image_after_seconds)
            with contextlib.suppress(JobLookupError):
                self._scheduler.modify_job(self._CYCLING_JOB_ID, next_run_time=next_run_time)

    def stop(self):
        """Stop the scheduler without changing the saved preference for the next startup."""
        self._scheduler.remove_all_jobs()
        with contextlib.suppress(SchedulerNotRunningError):
            self._scheduler.pause()
