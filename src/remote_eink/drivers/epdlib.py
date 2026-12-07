from io import BytesIO
from typing import override

from epdlib.drivers import Driver
from PIL import Image as PILImage
from PIL import ImageOps

from remote_eink.drivers.base import BaseDisplayDriver


class EpdlibDisplayDriver(BaseDisplayDriver):
    """
    Adapt an epdlib v1 driver.

    Images are fitted to the panel with white padding, preserving their aspect ratio. Wake is deferred until the next
    write or clear, as required by epdlib's public API.

    Thread safe (see `BaseDisplayDriver`).
    """

    def __init__(self, device_driver: Driver):
        super().__init__()
        self._device_driver = device_driver
        self._closed = True
        self._wake()

    @property
    def size(self) -> tuple[int, int]:
        return self._device_driver.info.width, self._device_driver.info.height

    @override
    def _display(self, image_data: bytes):
        with PILImage.open(BytesIO(image_data)) as source:
            image = source.convert("RGBA")
            background = PILImage.new("RGBA", image.size, "white")
            image = PILImage.alpha_composite(background, image).convert("RGB")
            image = ImageOps.pad(image, self.size, method=PILImage.Resampling.LANCZOS, color="white")
            self._device_driver.write(image)

    @override
    def _clear(self):
        self._device_driver.clear()

    @override
    def _sleep(self):
        self._device_driver.sleep()

    @override
    def _wake(self):
        if self._closed:
            try:
                self._device_driver.init()
            except Exception:
                self._device_driver.close()
                raise
            self._closed = False
        # epdlib wakes on write/clear. Reinitializing after sleep can reset the panel.

    def close(self):
        # Wait for any write in progress rather than closing the device under it.
        with self._lock:
            try:
                self._device_driver.close()
            finally:
                self._closed = True
                self._sleeping = True
                self._image = None
