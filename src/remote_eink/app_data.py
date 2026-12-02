import os
from collections.abc import Callable, Iterable, Mapping
from threading import Thread
from typing import Any

from remote_eink.controllers.base import DisplayController
from remote_eink.multiprocess import DEFAULT_REQUEST_TIMEOUT, CommunicationPipe, _validate_timeout

apps_data: dict[str, "AppData"] = {}


def _use_only_in_created_process(wrappable: Callable) -> Callable:
    """
    Wraps the given `AppData` method such that it can only be called in the process that created it.
    :return: wrapped callable
    """

    def wrapped(self: "AppData", *args, **kwargs) -> Any:
        if os.getpid() != self._created_pid:
            raise RuntimeError("Cannot call function in process other than that which the app is created in")
        return wrappable(self, *args, **kwargs)

    return wrapped


class AppData:
    """
    Data used in Flask application.
    """

    @property
    def communication_pipe(self) -> CommunicationPipe:
        if self._communication_pipe is None:
            raise RuntimeError("Application data has been destroyed")
        return self._communication_pipe

    @property
    @_use_only_in_created_process
    def display_controllers(self) -> Mapping[str, DisplayController]:
        return dict(self._display_controllers)

    def __init__(
        self, display_controllers: Iterable[DisplayController], *, request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    ):
        """
        Constructor.
        :param display_controllers: display controllers
        """
        self._display_controllers: dict[str, DisplayController] = {}

        self._communication_pipe: CommunicationPipe | None = None
        self._created_pid = os.getpid()

        for display_controller in display_controllers:
            self.add_display_controller(display_controller)

        communication_pipe = CommunicationPipe(request_timeout)
        self._communication_pipe = communication_pipe
        self._receiver_thread = Thread(target=communication_pipe.receiver.run, name="remote-eink-receiver", daemon=True)
        self._receiver_thread.start()

    @_use_only_in_created_process
    def add_display_controller(self, display_controller: DisplayController):
        """
        Adds the given display controller to the app data.
        :param display_controller: display controller to add
        :raises ValueError: if the given display controller is already in the display controllers data
        """
        if display_controller.identifier in self._display_controllers:
            raise ValueError(f'Display controller with ID "{display_controller.identifier}" already in collection')
        self._display_controllers[display_controller.identifier] = display_controller

    @_use_only_in_created_process
    def remove_display_controller(self, display_controller: DisplayController):
        """
        Removes the given display controller from the data.
        """
        del self._display_controllers[display_controller.identifier]

    @_use_only_in_created_process
    def destroy(self, timeout_in_seconds: float = 5.0):
        """
        Functionally destroy the app data by clearing its data and stopping the communication receiver.
        """
        _validate_timeout(timeout_in_seconds)
        if self._communication_pipe is None:
            return
        self._communication_pipe.close()
        self._receiver_thread.join(timeout_in_seconds)
        if self._receiver_thread.is_alive():
            raise TimeoutError("Interprocess receiver did not stop before the shutdown deadline")
        self._communication_pipe = None
        self._display_controllers.clear()
