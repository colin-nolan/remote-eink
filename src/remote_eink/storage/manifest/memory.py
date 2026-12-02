from typing import override

from remote_eink.images import ImageMetadata, ImageType
from remote_eink.storage.manifest.base import Manifest, ManifestAlreadyExistsError, ManifestRecord


class InMemoryManifest(Manifest):
    """
    In memory manifest implementation.
    """

    def __init__(self):
        """
        Constructor.
        """
        self._manifest_records: dict[str, ManifestRecord] = {}

    @override
    def get_by_image_id(self, image_id: str) -> ManifestRecord | None:
        return self._manifest_records.get(image_id)

    @override
    def get_by_storage_location(self, storage_location: str) -> ManifestRecord | None:
        # Not optimising here unless actually required
        try:
            return next(
                filter(
                    lambda manifest_record: manifest_record.storage_location == storage_location,
                    self._manifest_records.values(),
                )
            )
        except StopIteration:
            return None

    @override
    def list(self) -> list[ManifestRecord]:
        return list(self._manifest_records.values())

    @override
    def add(self, image_id: str, image_type: ImageType, image_metadata: ImageMetadata, storage_location: str):
        if image_id in self._manifest_records:
            raise ManifestAlreadyExistsError(image_id)
        self._manifest_records[image_id] = ManifestRecord(image_id, image_type, image_metadata, storage_location)

    @override
    def remove(self, image_id: str) -> bool:
        try:
            del self._manifest_records[image_id]
            return True
        except KeyError:
            return False
