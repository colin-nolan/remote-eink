from functools import partial
from io import BytesIO
from math import ceil
from typing import override

from PIL import ExifTags, ImageOps
from PIL import Image as PilImage

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.memory import picture_memory
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.simple import SimpleImageTransformer

VIEWING_JPEG_QUALITY = 85
# Pictures kept in place of larger ones are still the originals people see, so are saved in high quality.
LIMITED_JPEG_QUALITY = 92
# Bytes per pixel that decoders of some formats use besides Pillow's copy of the picture, for buffers of their own
# that hold the whole picture (measured with Pillow 13 and pillow-heif 1.9, rounded up).
_DECODER_PIXEL_BYTES = {"AVIF": 6, "HEIF": 4, "WEBP": 12}
# JPEG can be decoded at these fractions of its size, which is what makes shrinking one cheap.
_JPEG_SCALES = (8, 4, 2, 1)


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

        with picture_memory.reserve(estimate_shrink_memory(source, max_edge), held=len(data)):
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


def limit_picture_size(image: Image, max_edge: int) -> Image:
    """
    Shrinks a picture larger than `max_edge`, to keep in place of it (e.g. when it is uploaded).

    Large pictures are slow to show and need a lot of memory to decode, more than a small device may have: a 48
    megapixel HEIC needs about 350MB. The smaller copy is an ordinary (baseline) JPEG, which can later be decoded at a
    fraction of its size, or a PNG when transparent. Its EXIF data is kept, including the orientation, which is left
    for the rotation transformer to apply (as for the original).
    :param image: picture to limit (not modified)
    :param max_edge: maximum length of the longest edge, in pixels
    :return: the picture if it is already within `max_edge`, else a smaller copy
    """
    if max_edge < 1:
        raise ValueError("Maximum image edge must be positive")
    data = image.data
    with PilImage.open(BytesIO(data)) as source:
        if max(source.size) <= max_edge:
            return image

        # Encoding the copy needs about as much again as the copy itself.
        needed = estimate_shrink_memory(source, max_edge) + _shrunk_bytes(source, max_edge)
        with picture_memory.reserve(needed, held=len(data)):
            transparent = source.has_transparency_data
            icc_profile = source.info.get("icc_profile")
            _shrink(source, max_edge)
            # Read once decoded: some decoders (e.g. HEIF's) apply the orientation themselves and then reset it.
            exif = source.getexif()
            with BytesIO() as output:
                if transparent:
                    with source.convert("RGBA") as converted:
                        converted.save(output, "PNG", exif=exif, icc_profile=icc_profile)
                    image_type = ImageType.PNG
                else:
                    mode = "L" if source.mode in ("1", "L", "I", "I;16", "F") else "RGB"
                    with source.convert(mode) as converted:
                        converted.save(output, "JPEG", quality=LIMITED_JPEG_QUALITY, exif=exif, icc_profile=icc_profile)
                    image_type = ImageType.JPG
                return DataBasedImage(image.identifier, output.getvalue(), image_type, image.metadata)


def estimate_shrink_memory(source: PilImage.Image, max_edge: int) -> int:
    """
    Estimates the memory needed to shrink a picture (as `_shrink` does) and make a copy of the result.

    Errs on the high side. Most of the memory is for decoding: a baseline JPEG can be decoded at an eighth, a quarter or
    half of its size, but a progressive JPEG keeps every coefficient of the whole picture while decoding, and other
    formats are decoded whole (some, such as HEIF and WebP, more than once over).
    :param source: picture, opened but not yet decoded (reading its header is enough)
    :param max_edge: maximum length of the longest edge after shrinking, in pixels
    :return: estimated bytes
    """
    width, height = source.size
    target_width, target_height = _shrunk_size(source.size, max_edge)
    pixel_bytes = _pixel_bytes(source.mode)
    decoding = 0
    if source.format == "JPEG":
        # As `PIL.JpegImagePlugin.JpegImageFile.draft` chooses (with the reducing gap of 1 that `_shrink` uses).
        most = min(width // target_width, height // target_height)
        scale = next((scale for scale in _JPEG_SCALES if scale <= most), 1)
        decoded_width, decoded_height = ceil(width / scale), ceil(height / scale)
        if source.info.get("progressive") or source.info.get("progression"):
            # Two bytes for each coefficient.
            decoding = ceil(width * height * _jpeg_samples_per_pixel(source)) * 2
    else:
        decoded_width, decoded_height = width, height
        decoding = width * height * _DECODER_PIXEL_BYTES.get(source.format or "", 0)
    decoded = decoded_width * decoded_height * pixel_bytes
    if source.mode in ("LA", "RGBA"):
        # Pillow resamples a premultiplied copy, so that transparent pixels' colours don't bleed into the rest.
        decoded *= 2
    # Pillow first reduces by a whole factor when it can (to within twice the target), then resamples across and down.
    factor_x = max(1, decoded_width // target_width)
    factor_y = max(1, decoded_height // target_height)
    reduced_height = ceil(decoded_height / factor_y)
    reduced = 0 if factor_x == factor_y == 1 else ceil(decoded_width / factor_x) * reduced_height * pixel_bytes
    resampled = target_width * reduced_height * pixel_bytes
    shrunk = target_width * target_height * pixel_bytes
    # The decoded picture is held while it is shrunk; then come a copy for the orientation and one for the mode.
    return decoding + decoded + reduced + resampled + 3 * shrunk


def _shrunk_size(size: tuple[int, int], max_edge: int) -> tuple[int, int]:
    longest_edge = max(size)
    return ceil(size[0] * max_edge / longest_edge), ceil(size[1] * max_edge / longest_edge)


def _shrunk_bytes(source: PilImage.Image, max_edge: int) -> int:
    width, height = _shrunk_size(source.size, max_edge)
    return width * height * _pixel_bytes(source.mode)


def _pixel_bytes(mode: str) -> int:
    # Pillow keeps single-band 8-bit pictures in a byte per pixel, and anything with more bands in four.
    if mode in ("1", "L", "P"):
        return 1
    return 2 if mode.startswith("I;16") else 4


def _jpeg_samples_per_pixel(source: PilImage.Image) -> float:
    # Each component's sampling factors, relative to the largest (e.g. 1.5 for the usual 4:2:0 colour).
    layers = getattr(source, "layer", None)
    if not layers:
        return 3.0
    most_horizontal = max(layer[1] for layer in layers)
    most_vertical = max(layer[2] for layer in layers)
    return sum(layer[1] * layer[2] for layer in layers) / (most_horizontal * most_vertical)


def _resize_image(image: Image, *, max_edge: int) -> Image:
    data = image.data
    with PilImage.open(BytesIO(data)) as source:
        if max(source.size) <= max_edge:
            return DataBasedImage(image.identifier, data, image.type, image.metadata)

        with picture_memory.reserve(estimate_shrink_memory(source, max_edge), held=len(data)):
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
    # Fit the decode target to the aspect ratio so wide and tall JPEGs also use decoder downsampling.
    source.thumbnail(_shrunk_size(source.size, max_edge), PilImage.Resampling.LANCZOS, reducing_gap=1.0)
