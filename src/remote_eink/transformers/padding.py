import math
from io import BytesIO
from typing import Any, override

from PIL import Image as PilImage
from PIL import ImageOps

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.base import BaseMutableImageTransformer, InvalidConfigurationError


class PaddingImageTransformer(BaseMutableImageTransformer):
    """
    Transformer that adds space around the picture on the display, so it shows smaller (zoomed out), or takes space
    away so it shows larger and cropped (zoomed in). It also moves the picture without changing its size, such as to
    centre it in a frame whose window is not over the middle of the display: adding to one side what is taken from the
    opposite one (e.g. `left` 10 and `right` -10 moves it 10 pixels right).

    The display's area is narrowed by `top`, `bottom`, `left` and `right` pixels (or widened, past the display's edges,
    by negative values). The picture is fitted to that area (as a display driver would fit it to the display, keeping
    its aspect ratio) and centred in it. Space left is white, or transparent for a picture with transparency, and
    anything past the display's edges is cut off. The result is the display's size, so place this after any transformer
    that changes the picture's shape (e.g. rotation).
    """

    TOP = "top"
    BOTTOM = "bottom"
    LEFT = "left"
    RIGHT = "right"
    SIDES = (TOP, BOTTOM, LEFT, RIGHT)

    @property
    def top(self) -> int:
        return self._saved(self.TOP)

    @top.setter
    def top(self, top: int):
        self._save(self.TOP, top)

    @property
    def bottom(self) -> int:
        return self._saved(self.BOTTOM)

    @bottom.setter
    def bottom(self, bottom: int):
        self._save(self.BOTTOM, bottom)

    @property
    def left(self) -> int:
        return self._saved(self.LEFT)

    @left.setter
    def left(self, left: int):
        self._save(self.LEFT, left)

    @property
    def right(self) -> int:
        return self._saved(self.RIGHT)

    @right.setter
    def right(self, right: int):
        self._save(self.RIGHT, right)

    @property
    def limits(self) -> dict[str, tuple[int, int]]:
        """
        Least and most padding for each side, in pixels. Opposite sides together leave at least one pixel of the
        display for the picture, and each can widen the area by at most half the display's width or height.
        """
        width, height = self.size
        horizontal = (-(width // 2), (width - 1) // 2)
        vertical = (-(height // 2), (height - 1) // 2)
        return {self.TOP: vertical, self.BOTTOM: vertical, self.LEFT: horizontal, self.RIGHT: horizontal}

    @property
    @override
    def cache_key(self) -> str:
        return f"size={self.size[0]}x{self.size[1]}"

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return {side: self._saved(side) for side in self.SIDES}

    @property
    @override
    def configuration_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                side: {
                    "type": "integer",
                    "minimum": minimum,
                    "maximum": maximum,
                    "description": f"Pixels of space at the {side}: negative crops the picture there instead",
                }
                for side, (minimum, maximum) in self.limits.items()
            },
            "additionalProperties": False,
        }

    @property
    @override
    def description(self) -> str:
        return "Adds space around the picture, or crops it"

    def __init__(
        self,
        size: tuple[int, int],
        identifier: str = "padding",
        active: bool = True,
        top: int = 0,
        bottom: int = 0,
        left: int = 0,
        right: int = 0,
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param size: size of the display (width, height), in pixels
        :param identifier: transformer's identifier
        :param active: whether the transformer is active
        :param top: pixels of space above the picture; negative crops the top instead
        :param bottom: pixels of space below the picture; negative crops the bottom instead
        :param left: pixels of space left of the picture; negative crops the left instead
        :param right: pixels of space right of the picture; negative crops the right instead
        :param configuration_store: display settings store; saved values take precedence over defaults
        """
        width, height = size
        if width < 1 or height < 1:
            raise ValueError("Display size must be positive")
        self.size = (width, height)
        super().__init__(identifier, active, configuration_store=configuration_store)
        for side, default in zip(self.SIDES, (top, bottom, left, right)):
            self.configuration_store.setdefault(self._configuration_key(side), self._validated(side, default))

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        # Validate the whole change before saving any of it.
        try:
            values = {key: self._validated(key, value) for key, value in configuration.items()}
        except ValueError as e:
            raise InvalidConfigurationError(configuration, str(e)) from e
        for key, value in values.items():
            setattr(self, key, value)

    @override
    def transform(self, image: Image) -> Image:
        top, bottom, left, right = (self._saved(side) for side in self.SIDES)
        if top == bottom == left == right == 0:
            return image
        width, height = self.size
        area = (width - left - right, height - top - bottom)
        with PilImage.open(BytesIO(image.data)) as source:
            transparent = source.has_transparency_data
            # Apply any orientation first, so that the picture is fitted as it is seen.
            with (
                ImageOps.exif_transpose(source) as oriented,
                oriented.convert("RGBA" if transparent else "RGB") as picture,
            ):
                fill = (255, 255, 255, 0) if transparent else "white"
                with ImageOps.pad(picture, area, method=PilImage.Resampling.LANCZOS, color=fill) as fitted:
                    result = PilImage.new(fitted.mode, self.size, fill)
                    result.paste(fitted, (left, top))
            with result, BytesIO() as output:
                result.save(output, "PNG", compress_level=1)
                return DataBasedImage(image.identifier, output.getvalue(), ImageType.PNG, image.metadata)

    def _saved(self, side: str) -> int:
        minimum, maximum = self.limits[side]
        # Saved for a larger display, it may be beyond this one's limits.
        return max(minimum, min(maximum, self.configuration_store[self._configuration_key(side)]))

    def _save(self, side: str, value: int):
        self.configuration_store[self._configuration_key(side)] = self._validated(side, value)

    def _validated(self, side: str, value: Any) -> int:
        if side not in self.SIDES:
            raise ValueError(f"unknown property: {side}")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value != int(value)
        ):
            raise ValueError(f"{side} must be a whole number of pixels")
        minimum, maximum = self.limits[side]
        if not minimum <= value <= maximum:
            raise ValueError(f"{side} must be from {minimum} to {maximum}")
        return int(value)
