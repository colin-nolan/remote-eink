from typing import override

from remote_eink.drivers.base import BaseDisplayDriver
from remote_eink.images import Image


class DummyBaseDisplayDriver(BaseDisplayDriver):
    """
    Dummy display driver.
    """

    def __init__(self, sleeping: bool = False, image: Image | None = None):
        self.operations: list[str] = []
        self.clear_error: Exception | None = None
        super().__init__(sleeping=sleeping, image=image)

    @override
    def _display(self, image_data: bytes):
        self.operations.append("display")

    @override
    def _clear(self):
        self.operations.append("clear")
        if self.clear_error is not None:
            raise self.clear_error

    @override
    def _sleep(self):
        self.operations.append("sleep")

    @override
    def _wake(self):
        self.operations.append("wake")
