from io import BytesIO
from typing import override

from epdlib.drivers import Driver
from PIL import Image as PILImage
from PIL import ImageOps

from remote_eink.drivers.base import BaseDisplayDriver
from remote_eink.images import DataBasedImage, Image, ImageType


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
    def screen_image(self, image: Image) -> Image:
        # The device converts what it is written to its mode (e.g. dithers it to black and white), so do the same.
        with self._fit(image.data) as fitted, self._device_driver.check_image(fitted) as screen, BytesIO() as output:
            screen.save(output, "PNG")
            return DataBasedImage(image.identifier, output.getvalue(), ImageType.PNG, image.metadata)

    @override
    def _display(self, image_data: bytes):
        self._open()
        with self._fit(image_data) as image:
            self._device_driver.write(image)

    def _fit(self, image_data: bytes) -> PILImage.Image:
        """
        Fits the image to the panel, on white.
        :param image_data: data of the image to fit
        :return: image the size of the panel, to give to the device
        """
        with PILImage.open(BytesIO(image_data)) as source, source.convert("RGBA") as image:
            background = PILImage.new("RGBA", image.size, "white")
            with PILImage.alpha_composite(background, image).convert("RGB") as flattened:
                return ImageOps.pad(flattened, self.size, method=PILImage.Resampling.LANCZOS, color="white")

    @override
    def _clear(self):
        self._open()
        self._device_driver.clear()

    @override
    def _sleep(self):
        self._open()
        try:
            self._device_driver.sleep()
        except Exception:
            # epdlib counts the device as asleep once it starts putting it to sleep, so asking again would do nothing,
            # yet a sleep that failed part way may have left it powered (e.g. it may not have reached deep sleep, or
            # had its power switched off). Close it, so that it is started again and then put to sleep in full next
            # time.
            self._close_device()
            raise

    @override
    def _wake(self):
        self._open()
        # epdlib wakes on write/clear. Reinitializing after sleep can reset the panel.

    def _open(self):
        """
        Starts the device if it is closed (e.g. at first, or after a sleep that failed).
        """
        if self._closed:
            try:
                self._device_driver.init()
            except Exception:
                self._device_driver.close()
                raise
            self._closed = False

    def _close_device(self):
        try:
            self._device_driver.close()
        finally:
            self._closed = True

    def close(self):
        # Wait for any write in progress rather than closing the device under it.
        with self._lock:
            try:
                self._close_device()
            finally:
                self._sleeping = True
                self._image = None
