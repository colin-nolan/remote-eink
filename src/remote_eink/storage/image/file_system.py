import hashlib
import os
from collections.abc import Iterable
from pathlib import Path
from typing import override

from remote_eink.images import Image, ImageDataReader
from remote_eink.storage.image.base import ManifestBasedImageStore
from remote_eink.storage.manifest.base import Manifest
from remote_eink.storage.manifest.tiny_db import TinyDbManifest


class FileSystemImageStore(ManifestBasedImageStore):
    """
    File system based image store.
    """

    @property
    @override
    def friendly_type_name(self) -> str:
        return "FileSystem"

    def __init__(self, root_directory: str, images: Iterable[Image] = (), manifest: Manifest | None = None):
        self._root_directory = root_directory
        if not os.path.exists(self._root_directory):
            os.makedirs(root_directory)
        if manifest is None:
            root = Path(self._root_directory)
            database = root / "manifest.json"
            if not database.is_file() and any(root.iterdir()):
                raise ValueError(f"Image directory must be empty unless it contains manifest.json: {root}")
            manifest = TinyDbManifest(str(database))
            # Persist the manifest even when the store starts without images.
            manifest.list()
        super().__init__(images, manifest)

    @override
    def _get_image_reader(self, storage_location: str) -> ImageDataReader:
        path = os.path.join(self._root_directory, storage_location)
        if not os.path.exists(path):
            raise AssertionError(f"Expected image to exist at location: {path}")

        # Not using lambda as observing file not closed warnings
        def reader() -> bytes:
            with open(path, "rb") as file:
                return file.read()

        return reader

    @override
    def _add_to_storage_location(self, image: Image, suffix: str = "") -> str:
        md5 = hashlib.md5(image.data).hexdigest()
        storage_location = f"{md5}{suffix}.{image.type.value}"

        if self._manifest.get_by_storage_location(storage_location) is not None:
            # Name collision - add suffix
            dash_index = suffix.rfind("-")
            if dash_index == "-1" or not suffix[dash_index:].isdigit():
                suffix = f"{suffix}-1"
            else:
                suffix = f"{suffix}{suffix[0:dash_index]}{int(suffix[dash_index:]) + 1}"
            return self._add_to_storage_location(image, suffix)

        path = os.path.join(self._root_directory, storage_location)
        if os.path.exists(path):
            raise AssertionError(f"File already exists: {path}")
        with open(path, "wb") as file:
            file.write(image.data)
        return storage_location

    @override
    def _remove_from_storage_location(self, storage_location: str):
        path = os.path.join(self._root_directory, storage_location)
        assert os.path.exists(path)
        os.remove(path)
