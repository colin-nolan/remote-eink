from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override
from unittest import TestCase
from unittest.mock import patch

from epdlib.drivers import DisplayError
from epdlib.drivers.virtual import VirtualDriver
from epdlib.modes import ScreenMode
from PIL import Image as PILImage

from remote_eink.drivers.epdlib import EpdlibDisplayDriver
from remote_eink.images import DataBasedImage, ImageType


def _image(size=(8, 4), color="black"):
    data = BytesIO()
    PILImage.new("RGBA", size, color).save(data, format="PNG")
    return DataBasedImage("test", data.getvalue(), ImageType.PNG)


class TestEpdlibDisplayDriver(TestCase):
    @override
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.device = VirtualDriver(8, 8, ScreenMode.rgb(), self.folder.name)
        self.driver = EpdlibDisplayDriver(self.device)
        self.addCleanup(self.driver.close)

    def test_fits_image_with_white_padding(self):
        image = _image()
        self.driver.display(image)
        with PILImage.open(Path(self.folder.name) / "latest.png") as result:
            self.assertEqual(result.size, (8, 8))
            self.assertEqual(result.getpixel((4, 0)), (255, 255, 255))
            self.assertEqual(result.getpixel((4, 4)), (0, 0, 0))
            self.assertEqual(result.getpixel((4, 7)), (255, 255, 255))
        self.assertEqual(self.driver.image, image)

    def test_transparency_is_composited_on_white(self):
        self.driver.display(_image((8, 8), (0, 0, 0, 0)))
        self.assertEqual(self.device.image.getpixel((4, 4)), (255, 255, 255))

    def test_screen_mode_conversion_is_delegated(self):
        self.device.info = type(self.device.info)("bw", 8, 8, ScreenMode.bw())
        self.driver.display(_image((16, 16)))
        self.assertEqual(self.device.image.mode, "1")
        self.assertEqual(self.device.image.size, (8, 8))

    def test_screen_image_has_the_pixels_the_device_is_given(self):
        self.device.info = type(self.device.info)("bw", 8, 8, ScreenMode.bw())
        gradient = PILImage.linear_gradient("L").resize((16, 8)).convert("RGB")
        with BytesIO() as data:
            gradient.save(data, "PNG")
            image = DataBasedImage("test", data.getvalue(), ImageType.PNG, {"rotation": 90})

        screen = self.driver.screen_image(image)
        self.assertIsNone(self.device.image)
        self.assertIsNone(self.driver.image)
        self.assertEqual(
            (image.identifier, image.metadata, ImageType.PNG), (screen.identifier, screen.metadata, screen.type)
        )

        self.driver.display(image)
        assert self.device.image is not None
        with PILImage.open(BytesIO(screen.data)) as result:
            self.assertEqual((8, 8), result.size)
            self.assertEqual(self.device.image.mode, result.mode)
            self.assertEqual(self.device.image.tobytes(), result.tobytes())
            # Dithered (a mix of black and white), not just thresholded.
            self.assertEqual(2, len(result.getcolors() or []))

    def test_wake_does_not_reinitialize_sleeping_panel(self):
        self.driver.sleep()
        self.assertTrue(self.driver.sleeping)
        self.assertTrue(self.device.asleep)
        with patch.object(self.device, "init", wraps=self.device.init) as init:
            self.driver.wake()
            self.assertFalse(self.driver.sleeping)
            self.driver.display(_image())
            init.assert_not_called()
        self.assertTrue(self.device.awake)

    def test_clear_wakes_and_clears(self):
        self.driver.display(_image())
        self.driver.sleep()
        self.driver.clear()
        self.assertFalse(self.driver.sleeping)
        self.assertTrue(self.device.awake)
        self.assertIsNone(self.driver.image)
        self.assertEqual(self.device.image.getpixel((4, 4)), (255, 255, 255))

    def test_close_releases_connections_and_next_display_initializes(self):
        image = _image()
        self.driver.display(image)
        self.driver.close()
        self.driver.close()
        self.assertFalse(self.device.awake)
        self.assertTrue(self.driver.sleeping)
        with patch.object(self.device, "init", wraps=self.device.init) as init:
            self.driver.display(image)
            init.assert_called_once_with()
        self.assertTrue(self.device.awake)
        self.assertEqual(self.driver.image, image)

    def _fail_first_sleep(self):
        """
        Makes the device's next sleep fail part way, as an epdlib driver does: counted as asleep, but not put to sleep.
        """
        sleep = self.device.sleep
        failed = False

        def fail_once():
            nonlocal failed
            if failed:
                return sleep()
            failed = True
            self.device.asleep = True
            raise DisplayError("busy pin stayed on")

        return patch.object(self.device, "sleep", side_effect=fail_once)

    def test_sleep_after_failed_sleep_starts_device_again_and_sleeps_it(self):
        with self._fail_first_sleep() as sleep:
            with self.assertRaisesRegex(DisplayError, "busy pin stayed on"):
                self.driver.sleep()
            self.assertFalse(self.driver.sleeping)
            with patch.object(self.device, "init", wraps=self.device.init) as init:
                self.driver.sleep()
                init.assert_called_once_with()
        self.assertEqual(2, sleep.call_count)
        self.assertTrue(self.device.asleep)
        self.assertTrue(self.driver.sleeping)

    def test_display_after_failed_sleep_starts_device_again(self):
        image = _image()
        with self._fail_first_sleep(), self.assertRaises(DisplayError):
            self.driver.sleep()
        self.driver.display(image)
        self.assertTrue(self.device.awake)
        self.assertEqual(self.driver.image, image)

    def test_write_failure_preserves_current_image(self):
        original = _image()
        self.driver.display(original)
        with (
            patch.object(self.device, "write", side_effect=DisplayError("write failed")),
            self.assertRaisesRegex(DisplayError, "write failed"),
        ):
            self.driver.display(_image(color="red"))
        self.assertEqual(self.driver.image, original)

    def test_failed_initialization_releases_connections(self):
        with (
            patch.object(self.device, "init", side_effect=DisplayError("init failed")),
            patch.object(self.device, "close", wraps=self.device.close) as close,
        ):
            with self.assertRaisesRegex(DisplayError, "init failed"):
                EpdlibDisplayDriver(self.device)
            close.assert_called_once_with()
