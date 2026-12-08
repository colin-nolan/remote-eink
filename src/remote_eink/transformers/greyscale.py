from io import BytesIO
from typing import Any, override

from PIL import ExifTags
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.base import BaseMutableImageTransformer, InvalidConfigurationError


class GreyscaleImageTransformer(BaseMutableImageTransformer):
    """
    Transformer that turns a picture into shades of grey, by its brightness. Transparency is kept.

    Suited to displays without colour, such as black and white e-paper, so that the picture is reduced to what they can
    show from its brightness alone.
    """

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return {}

    @property
    @override
    def description(self) -> str:
        return "Shows the picture in shades of grey"

    def __init__(
        self,
        identifier: str = "greyscale",
        active: bool = True,
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param identifier: transformer's identifier
        :param active: whether the transformer is active
        :param configuration_store: display settings store (e.g. to keep whether the transformer is active)
        """
        super().__init__(identifier, active, configuration_store=configuration_store)

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        if len(configuration) > 0:
            raise InvalidConfigurationError(configuration, "there are no settings")

    @override
    def transform(self, image: Image) -> Image:
        with PilImage.open(BytesIO(image.data)) as source:
            # Keep the orientation for a later transformer to apply (e.g. rotation), without unrelated EXIF fields.
            orientation = source.getexif().get(ExifTags.Base.Orientation)
            exif = PilImage.Exif()
            if orientation is not None:
                exif[ExifTags.Base.Orientation] = orientation

            mode = "LA" if source.has_transparency_data else "L"
            with source.convert(mode) as grey, BytesIO() as output:
                grey.save(output, "PNG", compress_level=1, exif=exif)
                return DataBasedImage(image.identifier, output.getvalue(), ImageType.PNG, image.metadata)
