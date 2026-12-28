"""Catalog vocabulary is explicit and never promoted to measured capabilities."""

from pathlib import Path
import tempfile
import unittest

import model_catalog


class CatalogTests(unittest.TestCase):
    def test_bundled_catalog_and_matches(self):
        catalog = model_catalog.load()
        self.assertEqual(len(catalog["models"]), 5)
        self.assertEqual(model_catalog.families(catalog)["X_G4"], ("gemma4", "g4"))
        self.assertEqual(model_catalog.families(catalog)["D_Q4"], ("qwen435ba3b", "qwen4"))
        matches = model_catalog.match(["org/Gemma-4-8bit"], catalog)
        self.assertEqual(matches[0]["id"], "gemma-4")
        self.assertEqual(matches[0]["basis"], "name_alias")
        self.assertEqual(matches[0]["verification"], "unverified")
        self.assertEqual(model_catalog.match(["unrelated-model"], catalog), [])
        self.assertEqual(len(model_catalog.match(["Gemma-4", "Qwen4-35B-A3B"], catalog)), 2)
        self.assertEqual(model_catalog.gguf_label(15, catalog), "Q4_K_M")
        self.assertEqual(model_catalog.gguf_label(7, catalog), "Q8_0")
        self.assertIsNone(model_catalog.gguf_label(999, catalog))
        self.assertIsNone(model_catalog.gguf_label(True, catalog))

    def test_invalid_or_overstated_catalog(self):
        raw = model_catalog.PATH.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.toml"
            for content in (raw.replace('schema_version = 1', 'schema_version = 99'),
                            raw.replace('verification = "unverified"', 'verification = "verified"', 1),
                            raw.replace('profile = "X_G4"', 'profile = "X_I2M"'),
                            "x" * (model_catalog._LIMIT + 1)):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    model_catalog.load(path)

    def test_invalid_or_duplicate_gguf_file_type(self):
        raw = model_catalog.PATH.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "models.toml"
            for content in (raw.replace('gguf_file_type = 15', 'gguf_file_type = 7'),
                            raw.replace('gguf_file_type = 15', 'gguf_file_type = true'),
                            raw.replace('gguf_file_type = 15', 'gguf_file_type = 15.0'),
                            raw.replace('gguf_file_type = 15', 'gguf_file_type = "15"'),
                            raw.replace('gguf_file_type = 15', 'gguf_file_type = -1'),
                            raw.replace('gguf_file_type = 15', 'gguf_file_type = 4294967296'),
                            raw.replace('format = "gguf"', 'format = "safetensors"', 1)):
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    model_catalog.load(path)


if __name__ == "__main__":
    unittest.main()
