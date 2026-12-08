from functools import partial
from io import BytesIO
from math import ceil
from typing import override

from PIL import ExifTags, ImageOps
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.simple import SimpleImageTransformer

VIEWING_JPEG_QUALITY = 85


class ResizeImageTransformer(SimpleImageTransformer):
    """Downsample a working copy before other display transformations."""

    def __init__(self, max_edge: int, *, configuration_store: ConfigurationStore | None = None):
        """
        Constructor.
        :param max_edge: maximum length of the longest edge, in pixels
        :param configuration_store: settings store (e.g. to keep whether the transformer is active)
        """
        if max_edge < 1:
            raise ValueError("Maximum image edge must be positive")
        super().__init__(
            partial(_resize_image, max_edge=max_edge),
            identifier="resize",
            description="Fit picture to size of frame",
            configuration_store=configuration_store,
        )
        self.max_edge = max_edge

    @property
    @override
    def cache_key(self) -> str:
        return f"max_edge={self.max_edge}"


def resize_for_viewing(image: Image, max_edge: int) -> Image:
    """
    Downsample a copy of the image for viewing elsewhere, such as in a browser.

    Unlike `ResizeImageTransformer`, the EXIF orientation is applied to the pixels and the copy is compactly encoded
    (JPEG, or PNG when transparent), since it is sent over the network rather than on to other transformers.
    :param image: image to downsample (not modified)
    :param max_edge: maximum length of the longest edge, in pixels
    :return: the image if it is already within `max_edge`, else a downsampled copy
    """
    if max_edge < 1:
        raise ValueError("Maximum image edge must be positive")
    data = image.data
    with PilImage.open(BytesIO(data)) as source:
        if max(source.size) <= max_edge:
            return DataBasedImage(image.identifier, data, image.type, image.metadata)

        transparent = source.has_transparency_data
        _shrink(source, max_edge)
        with ImageOps.exif_transpose(source) as oriented, BytesIO() as output:
            if transparent:
                with oriented.convert("RGBA") as converted:
                    converted.save(output, "PNG")
                image_type = ImageType.PNG
            else:
                with oriented.convert("RGB") as converted:
                    converted.save(output, "JPEG", quality=VIEWING_JPEG_QUALITY)
                image_type = ImageType.JPG
            return DataBasedImage(image.identifier, output.getvalue(), image_type, image.metadata)


def _resize_image(image: Image, *, max_edge: int) -> Image:
    data = image.data
    with PilImage.open(BytesIO(data)) as source:
        if max(source.size) <= max_edge:
            return DataBasedImage(image.identifier, data, image.type, image.metadata)

        _shrink(source, max_edge)

        # Carry the orientation to the rotation transformer without copying unrelated EXIF fields.
        orientation = source.getexif().get(ExifTags.Base.Orientation)
        exif = PilImage.Exif()
        if orientation is not None:
            exif[ExifTags.Base.Orientation] = orientation

        mode = "RGBA" if source.has_transparency_data else "RGB"
        with source.convert(mode) as resized, BytesIO() as output:
            resized.save(output, "PNG", compress_level=1, exif=exif)
            return DataBasedImage(image.identifier, output.getvalue(), ImageType.PNG, image.metadata)


def _shrink(source: PilImage.Image, max_edge: int):
    """Shrink the image in place so that its longest edge is at most `max_edge`."""
    longest_edge = max(source.size)
    # Fit the decode target to the aspect ratio so wide and tall JPEGs also use decoder downsampling.
    width = ceil(source.width * max_edge / longest_edge)
    height = ceil(source.height * max_edge / longest_edge)
    source.thumbnail((width, height), PilImage.Resampling.LANCZOS, reducing_gap=1.0)
