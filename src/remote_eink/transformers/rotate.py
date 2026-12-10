from enum import Enum, unique
from io import BytesIO
from types import MappingProxyType
from typing import Annotated, override

from PIL import ExifTags, ImageColor, ImageOps
from PIL import Image as PilImage
from pydantic import AfterValidator, Field

from remote_eink.images import FunctionBasedImage, Image, ImageMetadata
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.base import ImageTypeToPillowFormat, InvalidConfigurationError
from remote_eink.transformers.settings import Settings, SettingsImageTransformer

ROTATION_METADATA_KEY = "rotation"


@unique
class RotateConfigurationParameter(Enum):
    """
    Configuration parameters that can be used to alter the function of a `RotateImageTransformer`.
    """

    ANGLE = "angle"
    EXPAND = "expand"
    FILL_COLOR = "fill_color"


def _colour(value: str) -> str:
    try:
        ImageColor.getrgb(value)
    except ValueError as e:
        raise ValueError("must be a colour, such as white or #ffffff") from e
    return value


class RotateSettings(Settings):
    angle: float = Field(description="Angle to rotate by, in degrees counter-clockwise")
    expand: bool = Field(description="Whether to enlarge the picture to hold the whole of the rotated image")
    fill_color: Annotated[str, AfterValidator(_colour)] = Field(
        description="Colour of any area outside the rotated image", json_schema_extra={"format": "color"}
    )


class RotateImageTransformer(SettingsImageTransformer):
    """
    Transformer that rotates the image by a common angle (the rotation on the image itself is ignored).
    """

    SETTINGS = RotateSettings

    @property
    def angle(self) -> float:
        return self._setting(RotateConfigurationParameter.ANGLE.value)

    @angle.setter
    def angle(self, angle: float):
        self.modify_configuration({RotateConfigurationParameter.ANGLE.value: angle})

    @property
    def expand(self) -> bool:
        return self._setting(RotateConfigurationParameter.EXPAND.value)

    @expand.setter
    def expand(self, expand: bool):
        self.modify_configuration({RotateConfigurationParameter.EXPAND.value: expand})

    @property
    def fill_color(self) -> str:
        return self._setting(RotateConfigurationParameter.FILL_COLOR.value)

    @fill_color.setter
    def fill_color(self, fill_color: str):
        self.modify_configuration({RotateConfigurationParameter.FILL_COLOR.value: fill_color})

    @staticmethod
    def rotate(image: Image, angle: float, expand: bool, fill_color: str) -> bytes:
        """
        Rotates the given image according to the given specification.
        :param image: image to rotate
        :param angle: counter clockwise angle (in degrees) to rotate image by
        :param expand: if true, expands the output image to make it large enough to hold the entire rotated image
                       If false, makes the output image the same size as the input image.
        :param fill_color: color for area outside the rotated image
        :return: bytes of rotated image
        """
        image_data = PilImage.open(BytesIO(image.data))
        # Photos (e.g. from phones) often store their pixels sideways with an EXIF tag saying how to turn them upright.
        # Browsers and photo viewers obey it, so apply it first: the angle is then relative to the upright picture
        # people see elsewhere (e.g. in the UI), rather than to the stored pixels.
        oriented = image_data.getexif().get(ExifTags.Base.Orientation, 1) not in (1, None)
        if angle % 360 == 0 and not oriented:
            return image.data
        # Removes the orientation tag once applied, so it cannot be applied again downstream
        image_data = ImageOps.exif_transpose(image_data)
        if angle % 360 != 0:
            image_data = image_data.rotate(angle, expand=expand, fillcolor=fill_color)
        byte_io = BytesIO()
        image_data.save(byte_io, ImageTypeToPillowFormat[image.type])
        return byte_io.getvalue()

    @property
    @override
    def description(self) -> str:
        return "Rotates an image"

    def __init__(
        self,
        identifier: str = "rotate",
        active: bool = True,
        angle: float = 0.0,
        expand: bool = True,
        fill_color: str = "white",
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param identifier: transformer's identifier
        :param active: see `RotateImageTransformer.rotate`
        :param angle: see `RotateImageTransformer.rotate`
        :param expand: see `RotateImageTransformer.rotate`
        :param fill_color: see `RotateImageTransformer.rotate`
        :param configuration_store: display settings store; saved values take precedence over defaults
        """
        super().__init__(
            identifier,
            active,
            {
                RotateConfigurationParameter.ANGLE.value: angle,
                RotateConfigurationParameter.EXPAND.value: expand,
                RotateConfigurationParameter.FILL_COLOR.value: fill_color,
            },
            configuration_store=configuration_store,
        )

    @override
    def transform(self, image: Image) -> Image:
        return self._rotated(image, self.angle)

    def _rotated(self, image: Image, angle: float, metadata: ImageMetadata = MappingProxyType({})) -> Image:
        """
        Gets the given image rotated by the given angle, using this transformer's current settings.
        :param image: image to rotate
        :param angle: counter clockwise angle (in degrees) to rotate by
        :param metadata: metadata for the rotated image
        :return: the rotated image
        """
        # The image data is produced lazily, so capture the settings now: reading them later would give an image made
        # before a configuration change the new settings too (making it compare equal to an image made after it).
        expand, fill_color = self.expand, self.fill_color
        return FunctionBasedImage(
            image.identifier,
            lambda: RotateImageTransformer.rotate(image, angle, expand, fill_color),
            image.type,
            metadata,
        )


class ImageRotationAwareRotateImageTransformer(RotateImageTransformer):
    """
    Transformer that rotates the image by a common angle in addition to the specific rotation set on the image.
    """

    @property
    @override
    def description(self) -> str:
        return "Rotates an image, in addition to applying the image specific rotation"

    @override
    def transform(self, image: Image) -> Image:
        image_rotation = image.metadata.get(ROTATION_METADATA_KEY, 0)
        if not isinstance(image_rotation, (int, float)):
            raise InvalidConfigurationError("Image rotation must be a number")
        return self._rotated(image, self.angle + image_rotation, image.metadata)
