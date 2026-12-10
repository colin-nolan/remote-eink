import json
import tempfile
import unittest
from pathlib import Path

from remote_eink.images import ImageType
from remote_eink.storage.manifest.tiny_db import TinyDbManifest


class TestTinyDbManifest(unittest.TestCase):
    def test_enum_round_trip_preserves_existing_storage_format(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            manifest = TinyDbManifest(str(path))
            for image_type in ImageType:
                manifest.add(image_type.name, image_type, {"rotation": 90}, f"/{image_type.name}")

            stored_records = json.loads(path.read_text())["_default"].values()
            self.assertCountEqual(
                [image_type.name for image_type in ImageType], [r["image_type"] for r in stored_records]
            )

            reopened = TinyDbManifest(str(path))
            self.assertEqual(len(ImageType), len(reopened.list()))
            for image_type in ImageType:
                record = reopened.get_by_image_id(image_type.name)
                self.assertEqual(image_type, record.image_type)
                self.assertEqual({"rotation": 90}, record.metadata)
                self.assertEqual(record, reopened.get_by_storage_location(f"/{image_type.name}"))

    def test_unknown_enum_in_existing_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            path.write_text(
                json.dumps(
                    {
                        "_default": {
                            "1": {"id": "bad", "image_type": "INVALID", "metadata": {}, "storage_location": "/bad"}
                        }
                    }
                )
            )
            with self.assertRaisesRegex(ValueError, "Unknown image type in manifest: INVALID"):
                TinyDbManifest(str(path)).get_by_image_id("bad")
