from collections.abc import Iterable
from typing import override

from remote_eink.images import FunctionBasedImage, Image, ImageMetadata
from remote_eink.storage.image.base import BaseImageStore, ImageAlreadyExistsError


class InMemoryImageStore(BaseImageStore):
    """
    In memory image store.
    """

    @property
    @override
    def friendly_type_name(self) -> str:
        return "InMemory"

    def __init__(self, images: Iterable[Image] = ()):
        self._images: dict[str, Image] = {}
        super().__init__(images)

    @override
    def _get(self, image_id: str) -> Image | None:
        return self._images.get(image_id)

    @override
    def _list(self) -> list[Image]:
        return sorted(list(self._images.values()), key=lambda image: image.identifier)

    @override
    def _add(self, image: Image):
        assert isinstance(image, Image)
        if self.get(image.identifier) is not None:
            raise ImageAlreadyExistsError(image.identifier)
        self._images[image.identifier] = image

    @override
    def _update_metadata(self, image_id: str, metadata: ImageMetadata) -> bool:
        image = self._images.get(image_id)
        if image is None:
            return False
        self._images[image_id] = FunctionBasedImage(image_id, lambda: image.data, image.type, metadata)
        return True

    @override
    def _remove(self, image_id: str) -> bool:
        assert isinstance(image_id, str)
        try:
            del self._images[image_id]
            return True
        except KeyError:
            return False
