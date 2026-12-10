from io import BytesIO
from typing import override

from PIL import ExifTags, ImageMath, ImageOps
from PIL import Image as PilImage
from pydantic import Field

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.settings import Settings, SettingsImageTransformer

# Size of the areas whose overall brightness is evened out, as a fraction of the image's longest edge.
_AREA_FRACTION = 1 / 16
# How strong a change in brightness must be to count as the edge of an area (e.g. a horizon) rather than detail within
# it. Lower follows edges more closely (and keeps more texture in the areas); higher smooths over them (and risks
# halos around edges). The scale is that of brightness, 0 to 255.
_EDGE_THRESHOLD = (0.1 * 255) ** 2
# Percentage of the darkest and brightest pixels allowed to become black and white when stretching the brightness.
_STRETCH_CUTOFF = 0.5
_MID_GREY = 128
_MAX_STRENGTH = 1.0
_MAX_DETAIL = 4.0


class ContrastSettings(Settings):
    strength: float = Field(
        ge=0,
        le=_MAX_STRENGTH,
        description="How far to pull bright and dark areas towards mid-grey (1 makes them equal)",
    )
    detail: float = Field(ge=0, le=_MAX_DETAIL, description="How much to scale fine detail by (1 keeps it as it is)")


class ContrastImageTransformer(SettingsImageTransformer):
    """
    Transformer that evens out large bright and dark areas, such as a bright sky over a dark foreground, and makes the
    most of the range from black to white. Suited to displays with little tonal range, such as black and white e-paper.

    The brightness is first stretched to cover black to white. It is then split into the overall brightness of each
    area and the detail within it, using an edge-preserving filter so that areas end at edges (such as a horizon)
    without halos. The overall brightness of each area is pulled towards mid-grey by `strength`, and the detail is
    scaled by `detail`. Colour is kept: only brightness changes.
    """

    SETTINGS = ContrastSettings
    STRENGTH = "strength"
    DETAIL = "detail"
    MAX_STRENGTH = _MAX_STRENGTH
    MAX_DETAIL = _MAX_DETAIL

    @property
    def strength(self) -> float:
        return self._setting(self.STRENGTH)

    @strength.setter
    def strength(self, strength: float):
        self.modify_configuration({self.STRENGTH: strength})

    @property
    def detail(self) -> float:
        return self._setting(self.DETAIL)

    @detail.setter
    def detail(self, detail: float):
        self.modify_configuration({self.DETAIL: detail})

    @property
    @override
    def description(self) -> str:
        return "Evens out large bright and dark areas, such as a bright sky over a dark foreground"

    def __init__(
        self,
        identifier: str = "contrast",
        active: bool = True,
        strength: float = 0.5,
        detail: float = 1.5,
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param identifier: transformer's identifier
        :param active: whether the transformer is active
        :param strength: how far to pull the overall brightness of each area towards mid-grey, from 0 (not at all) to
                         1 (fully, so that all areas are equally bright)
        :param detail: factor to scale the detail within areas by, from 0 (remove) to `MAX_DETAIL`. 1 keeps it as it
                       is; more than 1 makes it stand out, which can help it survive dithering
        :param configuration_store: display settings store; saved values take precedence over defaults
        """
        super().__init__(
            identifier,
            active,
            {self.STRENGTH: strength, self.DETAIL: detail},
            configuration_store=configuration_store,
        )

    @override
    def transform(self, image: Image) -> Image:
        strength, detail = self.strength, self.detail
        with PilImage.open(BytesIO(image.data)) as source:
            # Keep the orientation for a later transformer to apply (e.g. rotation), without unrelated EXIF fields.
            orientation = source.getexif().get(ExifTags.Base.Orientation)
            exif = PilImage.Exif()
            if orientation is not None:
                exif[ExifTags.Base.Orientation] = orientation

            alpha = source.convert("RGBA").getchannel("A") if source.has_transparency_data else None
            with source.convert("RGB") as rgb:
                luma, blue_difference, red_difference = rgb.convert("YCbCr").split()
            luma = _even_out(luma, strength, detail)
            result = PilImage.merge("YCbCr", (luma, blue_difference, red_difference)).convert("RGB")
            if alpha is not None:
                result.putalpha(alpha)

            with result, BytesIO() as output:
                result.save(output, "PNG", compress_level=1, exif=exif)
                return DataBasedImage(image.identifier, output.getvalue(), ImageType.PNG, image.metadata)


def _even_out(luma: PilImage.Image, strength: float, detail: float) -> PilImage.Image:
    """
    Evens out the brightness of large areas in the given brightness ("L" mode) image, keeping (and scaling) the detail
    within them.
    """
    luma = ImageOps.autocontrast(luma, cutoff=_STRETCH_CUTOFF)
    brightness = luma.convert("F")
    radius = max(1, round(max(luma.size) * _AREA_FRACTION))
    areas = _edge_preserving_smooth(brightness, radius, _EDGE_THRESHOLD)
    return ImageMath.lambda_eval(
        lambda v: (v["areas"] - _MID_GREY) * (1 - strength) + _MID_GREY + (v["brightness"] - v["areas"]) * detail,
        brightness=brightness,
        areas=areas,
    ).convert("L")


def _edge_preserving_smooth(image: PilImage.Image, radius: int, threshold: float) -> PilImage.Image:
    """
    Smooths the given "F" mode image within areas, but not across strong edges, using a self-guided filter (He, Sun and
    Tang, "Guided Image Filtering").
    """
    mean = _local_mean(image, radius)
    square = ImageMath.lambda_eval(lambda v: v["i"] * v["i"], i=image)
    mean_square = _local_mean(square, radius)
    # Where the image varies a lot (an edge), follow it; where it varies little (within an area), use the local mean.
    follow = ImageMath.lambda_eval(
        lambda v: (v["ms"] - v["m"] * v["m"]) / (v["ms"] - v["m"] * v["m"] + threshold), m=mean, ms=mean_square
    )
    offset = ImageMath.lambda_eval(lambda v: v["m"] - v["f"] * v["m"], m=mean, f=follow)
    return ImageMath.lambda_eval(
        lambda v: v["f"] * v["i"] + v["o"],
        f=_local_mean(follow, radius),
        o=_local_mean(offset, radius),
        i=image,
    )


def _local_mean(image: PilImage.Image, radius: int) -> PilImage.Image:
    # Pillow cannot blur "F" mode images, but can resize them: averaging blocks then interpolating between them gives
    # a smooth local mean (as in the "fast guided filter").
    width, height = image.size
    reduced = (max(1, round(width / radius)), max(1, round(height / radius)))
    return image.resize(reduced, PilImage.Resampling.BOX).resize(image.size, PilImage.Resampling.BILINEAR)
