from collections.abc import Mapping
from typing import Any, override

from tinydb import Query, TinyDB

from remote_eink.images import ImageMetadata, ImageType
from remote_eink.storage.manifest.base import Manifest, ManifestAlreadyExistsError, ManifestRecord


def _to_document(record: ManifestRecord) -> dict[str, Any]:
    # Image types are kept by name (e.g. "JPG").
    return {
        "id": record.identifier,
        "image_type": record.image_type.name,
        "metadata": dict(record.metadata),
        "storage_location": record.storage_location,
    }


def _to_record(document: Mapping[str, Any]) -> ManifestRecord:
    try:
        image_type = ImageType[document["image_type"]]
    except KeyError as e:
        raise ValueError(f"Unknown image type in manifest: {document['image_type']}") from e
    return ManifestRecord(document["id"], image_type, document["metadata"], document["storage_location"])


class TinyDbManifest(Manifest):
    """
    TinyDB backed manifest implementation.
    """

    @property
    def database_location(self) -> str:
        return self._database_location

    def __init__(self, database_location: str):
        """
        Constructor.
        :param database_location: location of database on disk
        """
        self._database_location = database_location

    @override
    def get_by_image_id(self, image_id: str) -> ManifestRecord | None:
        with self._get_database_connection() as database:
            record = database.search(Query().id == image_id)
            if len(record) == 0:
                return None
            assert len(record) == 1
            return _to_record(record[0])

    @override
    def get_by_storage_location(self, storage_location: str) -> ManifestRecord | None:
        with self._get_database_connection() as database:
            record = database.search(Query().storage_location == storage_location)
            if len(record) == 0:
                return None
            assert len(record) == 1
            return _to_record(record[0])

    @override
    def list(self) -> list[ManifestRecord]:
        with self._get_database_connection() as database:
            return [_to_record(record) for record in database.all()]

    @override
    def add(self, image_id: str, image_type: ImageType, image_metadata: ImageMetadata, storage_location: str):
        if self.get_by_image_id(image_id):
            raise ManifestAlreadyExistsError(image_id)
        assert storage_location is not None
        manifest_record = ManifestRecord(image_id, image_type, image_metadata, storage_location)
        with self._get_database_connection() as database:
            database.insert(_to_document(manifest_record))

    @override
    def update_metadata(self, image_id: str, image_metadata: ImageMetadata) -> bool:
        with self._get_database_connection() as database:
            # Updates the document in place, so it keeps its position
            updated = database.update({"metadata": dict(image_metadata)}, Query().id == image_id)
            return len(updated) > 0

    @override
    def remove(self, image_id: str) -> bool:
        with self._get_database_connection() as database:
            deleted = database.remove(Query().id == image_id)
            return len(deleted) > 0

    def _get_database_connection(self) -> TinyDB:
        """
        Gets a connection to the TinyDB database.
        :return: open database connection (it is expected that the caller will close it after use)
        """
        # We could do some caching here if instantiating the database every time it's used proves to be expensive
        return TinyDB(self._database_location)
