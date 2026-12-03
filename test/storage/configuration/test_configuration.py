import json
import tempfile
import unittest
from pathlib import Path

from remote_eink.storage.configuration import InMemoryConfigurationStore, TinyDbConfigurationStore


class TestConfigurationStore(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "configuration.json"
        self.stores = (InMemoryConfigurationStore(), TinyDbConfigurationStore(str(self.path)))

    def test_mapping_and_defaults_preserve_false_and_null(self):
        for store in self.stores:
            with self.subTest(store=type(store).__name__):
                self.assertEqual(0, len(store))
                self.assertEqual(120, store.get("missing", 120))
                store["enabled"] = False
                store["optional"] = None
                store.setdefault("enabled", True)
                self.assertEqual({"enabled": False, "optional": None}, dict(store))
                store["enabled"] = True
                del store["optional"]
                self.assertEqual({"enabled": True}, dict(store))
                with self.assertRaises(KeyError):
                    del store["missing"]
                with self.assertRaises(KeyError):
                    store["missing"]

    def test_nested_values_are_copied_on_read_and_write(self):
        for store in self.stores:
            with self.subTest(store=type(store).__name__):
                value = {"colors": ["white"], "rotation": 90}
                store["transformer"] = value
                value["colors"].append("red")
                loaded = store["transformer"]
                loaded["colors"].append("blue")
                self.assertEqual({"colors": ["white"], "rotation": 90}, store["transformer"])

    def test_invalid_values_do_not_replace_saved_values(self):
        for store in self.stores:
            with self.subTest(store=type(store).__name__):
                store["angle"] = 90
                for value in (float("nan"), float("inf"), object()):
                    with self.assertRaises((TypeError, ValueError)):
                        store["angle"] = value
                    self.assertEqual(90, store["angle"])

    def test_persistent_stores_reopen_and_preserve_other_namespaces(self):
        first = TinyDbConfigurationStore(str(self.path), namespace="frame-one")
        second = TinyDbConfigurationStore(str(self.path), namespace="frame-two")
        first["angle"] = 90
        second["angle"] = 180
        reopened = TinyDbConfigurationStore(str(self.path), namespace="frame-one")
        self.assertEqual(90, reopened["angle"])
        reopened["cycle_after_seconds"] = 120
        first["angle"] = 270
        self.assertEqual({"angle": 270, "cycle_after_seconds": 120}, dict(reopened))
        self.assertEqual({"angle": 180}, dict(second))
        del reopened["angle"]
        self.assertNotIn("angle", first)

    def test_corrupt_file_is_not_overwritten(self):
        self.path.write_text("invalid json")
        with self.assertRaises(json.JSONDecodeError):
            self.stores[1]["angle"] = 90
        self.assertEqual("invalid json", self.path.read_text())
