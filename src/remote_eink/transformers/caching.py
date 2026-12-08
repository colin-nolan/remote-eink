import hashlib
import json
import os
from contextlib import suppress
from os import PathLike
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, override

from loguru import logger

from remote_eink.images import DataBasedImage, Image, ImageType
from remote_eink.transformers.base import ImageTransformer, WrappingImageTransformer

# Change when the layout of cache entries, or what goes into their keys, changes.
_FORMAT_VERSION = 1
_ENTRY_SUFFIX = ".cache"


class CachingImageTransformer(WrappingImageTransformer):
    """
    Wraps an image transformer, keeping its results on disk so that transforming the same image with the same settings
    again reads the earlier result rather than recomputing it. The cache outlives the process.

    A result is reused only when both of these are unchanged:
    - the image: its identifier, type, metadata and data
    - the wrapped transformer: its type, identifier, configuration, description and `cache_key`

    The wrapped transformer's output must therefore depend only on those. When its code changes how it transforms
    images, change `version` (or clear the cache) so that earlier results are not reused.

    Results are read eagerly, so the transformed image holds its data in memory rather than recomputing it lazily.
    Failing to read or write the cache does not fail the transform: the result is computed as if not cached.
    """

    @property
    def directory(self) -> Path:
        return self._directory

    def __init__(
        self,
        image_transformer: ImageTransformer,
        directory: str | PathLike[str],
        *,
        max_bytes: int | None = None,
        version: str = "",
    ):
        """
        Constructor.
        :param image_transformer: the image transformer to wrap
        :param directory: directory to keep cached results in (created if it does not exist). Use a separate directory
                          for each wrapped transformer: `clear` removes every cached result in it
        :param max_bytes: once the cache is larger than this, the least recently used results are removed. `None` for
                          no limit
        :param version: version of the wrapped transformer's behaviour; results cached under another version are not
                        reused
        """
        if max_bytes is not None and max_bytes < 0:
            raise ValueError("Maximum cache size cannot be negative")
        super().__init__(image_transformer)
        self._directory = Path(directory)
        self._directory.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max_bytes
        self._version = version

    @override
    def transform(self, image: Image) -> Image:
        # Read the data once: it may be read from disk, or computed by an earlier transformer.
        source = DataBasedImage(image.identifier, image.data, image.type, image.metadata)
        path = self._directory / f"{self._key(source)}{_ENTRY_SUFFIX}"

        cached = self._read(path)
        if cached is not None:
            logger.debug("Using cached result of transformer {} for image {}", self.identifier, image.identifier)
            return cached

        transformed = self.image_transformer.transform(source)
        result = DataBasedImage(transformed.identifier, transformed.data, transformed.type, transformed.metadata)
        self._write(path, result)
        return result

    def clear(self):
        """
        Removes all cached results.
        """
        for path in self._entries():
            path.unlink(missing_ok=True)

    def _key(self, image: Image) -> str:
        description = [
            _FORMAT_VERSION,
            self._version,
            f"{type(self.image_transformer).__module__}.{type(self.image_transformer).__qualname__}",
            self.identifier,
            self.configuration,
            self.description,
            self.cache_key,
            image.identifier,
            image.type.value,
            image.metadata,
        ]
        digest = hashlib.sha256(_to_json(description).encode())
        digest.update(b"\n")
        digest.update(image.data)
        return digest.hexdigest()

    def _read(self, path: Path) -> Image | None:
        try:
            with path.open("rb") as file:
                header = json.loads(file.readline())
                data = file.read()
            image = DataBasedImage(header["identifier"], data, ImageType(header["type"]), header["metadata"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("Ignoring unreadable cache entry {}: {}", path, error)
            path.unlink(missing_ok=True)
            return None
        # Mark as recently used, so it is among the last to be removed when the cache is too large.
        with suppress(OSError):
            os.utime(path)
        return image

    def _write(self, path: Path, image: Image):
        header = _to_json({"identifier": image.identifier, "type": image.type.value, "metadata": image.metadata})
        temporary_path = None
        try:
            # Write to a temporary file then move it into place, so a reader never sees a partly written entry.
            with NamedTemporaryFile(dir=self._directory, suffix=".tmp", delete=False) as file:
                temporary_path = Path(file.name)
                file.write(header.encode())
                file.write(b"\n")
                file.write(image.data)
            os.replace(temporary_path, path)
        except OSError as error:
            logger.warning("Could not cache result of transformer {}: {}", self.identifier, error)
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            return
        if self._max_bytes is not None:
            self._evict(self._max_bytes)

    def _evict(self, max_bytes: int):
        # Without a lock: other threads and processes (e.g. another transformer using the same directory) may remove
        # entries at the same time, so tolerate entries that have gone. The transformer is also sent between processes
        # (by pickling), which a lock would prevent.
        entries = []
        for path in self._entries():
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            entries.append((stat.st_mtime, stat.st_size, path))
        total = sum(size for _, size, _ in entries)
        for _, size, path in sorted(entries, key=lambda entry: entry[0]):
            if total <= max_bytes:
                break
            path.unlink(missing_ok=True)
            total -= size

    def _entries(self) -> list[Path]:
        return list(self._directory.glob(f"*{_ENTRY_SUFFIX}"))


def _to_json(value: Any) -> str:
    # Sorted, so that equal mappings give the same key. Without indentation, the output has no line breaks.
    return json.dumps(value, sort_keys=True, default=_mapping_to_dict)


def _mapping_to_dict(value: Any) -> Any:
    # Image metadata may be any mapping (e.g. `MappingProxyType`), which `json` does not serialise itself.
    if hasattr(value, "keys"):
        return dict(value)
    raise TypeError(f"Cannot serialise {type(value).__name__} for the image transformer cache")
