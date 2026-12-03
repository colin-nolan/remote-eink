import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import override

from remote_eink.storage.image.file_system import FileSystemImageStore
from remote_eink.storage.image.memory import InMemoryImageStore
from test.storage._common import BLACK_IMAGE, WHITE_IMAGE
from test.storage.image._common import AbstractTest


class TestFileSystemImageStore(AbstractTest.TestImageStore[InMemoryImageStore]):
    """
    Tests `FileSystemImageStore`.
    """

    @override
    def setUp(self):
        self._temp_directories = []
        super().setUp()

    @override
    def tearDown(self):
        super().tearDown()
        while len(self._temp_directories) > 0:
            directory = self._temp_directories.pop()
            shutil.rmtree(directory, ignore_errors=True)

    @override
    def create_image_store(self, *args, **kwargs) -> FileSystemImageStore:
        temp_directory = tempfile.mkdtemp()
        self._temp_directories.append(temp_directory)
        return FileSystemImageStore(temp_directory, *args, **kwargs)

    def test_init_with_images(self):
        image_store = self.create_image_store([WHITE_IMAGE, BLACK_IMAGE])
        self.assertCountEqual((WHITE_IMAGE, BLACK_IMAGE), image_store.list())

    def test_when_directory_not_exist(self):
        with tempfile.TemporaryDirectory() as temp_directory:
            storage_directory = f"{temp_directory}/does/not/exist"
            assert not os.path.exists(storage_directory)
            store = FileSystemImageStore(storage_directory)
            store.list()
            self.assertTrue(os.path.exists(storage_directory))

    def test_empty_directory_creates_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            store = FileSystemImageStore(directory)
            self.assertTrue((Path(directory) / "manifest.json").is_file())
            self.assertEqual([], store.list())

    def test_nonempty_directory_without_manifest_is_rejected_without_changes(self):
        for name in ("photo.jpg", ".hidden", "nested", "manifest.json"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                entry = root / name
                if name in ("nested", "manifest.json"):
                    entry.mkdir()
                else:
                    entry.write_bytes(b"existing content")
                with self.assertRaisesRegex(ValueError, "must be empty unless it contains manifest.json"):
                    FileSystemImageStore(directory)
                self.assertEqual([entry], list(root.iterdir()))
                if entry.is_file():
                    self.assertEqual(b"existing content", entry.read_bytes())

    def test_existing_manifest_is_reused_without_discovering_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            FileSystemImageStore(directory, [WHITE_IMAGE])
            manifest = Path(directory) / "manifest.json"
            original = manifest.read_bytes()
            extra = Path(directory) / "unregistered.jpg"
            extra.write_bytes(BLACK_IMAGE.data)
            reopened = FileSystemImageStore(directory)
            self.assertEqual([WHITE_IMAGE], reopened.list())
            self.assertEqual(original, manifest.read_bytes())
            self.assertEqual(BLACK_IMAGE.data, extra.read_bytes())


if __name__ == "__main__":
    unittest.main()
