"""Local fixtures generated on demand. No user weights, services or paths."""

import json
import os
from pathlib import Path
import tempfile
import struct
import unittest
from unittest.mock import patch

from fixtures.filegnos import fake_filegnos as fake_index
from model_inventory import default_roots, scan


GGUF = b"GGUF" + b"\0" * 100


class InventoryTests(unittest.TestCase):
    def setUp(self, *, fake_filegnos=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "models"
        self.root.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        if fake_filegnos:
            self.enterContext(fake_index())

    def test_roots(self):
        roots = default_roots(self.home)
        self.assertIn(self.home / ".omlx/models", roots)
        self.assertIn(self.home / ".cache/huggingface/hub", roots)
        self.assertIn(self.home / ".unsloth/studio/cache/huggingface/hub", roots)
        self.assertTrue(all(path.is_relative_to(self.home) and path != self.home for path in roots))
        os.environ.update(HF_HOME="~/hf", HF_HUB_CACHE=str(self.home / "alt"),
                          OMLX_MODEL_DIR=f"{self.home},~/work,/", UNSLOTH_STUDIO_HOME="~/u")
        roots = default_roots(self.home)
        for path in ("hf/hub", "alt", "work", "u/exports"):
            self.assertIn(self.home / path, roots)
        self.assertNotIn(self.home, roots)
        self.assertNotIn(Path("/"), roots)
        self.assertEqual(len(roots), len(set(roots)))

    def test_mac_omlx_and_xdg(self):
        bootstrap = self.home / "Library/Application Support/oMLX/base-path"
        bootstrap.parent.mkdir(parents=True)
        bootstrap.write_text("~/custom")
        base = self.home / "custom"
        base.mkdir()
        (base / "settings.json").write_text('{"model":{"model_dirs":["~/abc","~/xyz"]}}')
        os.environ["XDG_CACHE_HOME"] = "~/cache"
        roots = default_roots(self.home)
        for path in ("abc", "xyz", "cache/huggingface/hub"):
            self.assertIn(self.home / path, roots)

    def test_gguf_and_shards(self):
        for name in ("Normal.gguf", "model-00002-of-00002.gguf", "model-00001-of-00002.gguf",
                     "partial-00002-of-00002.gguf", "mmproj-model.gguf"):
            (self.root / name).write_bytes(GGUF)
        (self.root / "bad.gguf").write_bytes(b"bad!" * 30)
        records = scan([self.root, self.root, self.root / "absent"])
        self.assertEqual(len(records), 4)
        self.assertEqual(records, json.loads(json.dumps(records)))
        by_name = {r["name"]: r for r in records}
        self.assertEqual(set(by_name["model"]), {"path", "name", "bytes", "format", "aliases", "complete",
                                                "metadata", "catalog_matches"})
        self.assertEqual(by_name["model"]["bytes"], 2 * len(GGUF))
        self.assertTrue(by_name["model"]["path"].endswith("00001-of-00002.gguf"))
        self.assertTrue(by_name["model"]["complete"])
        self.assertTrue(by_name["Normal"]["complete"])
        self.assertFalse(by_name["partial"]["complete"])
        self.assertFalse(by_name["bad"]["complete"])

    @staticmethod
    def gguf(entries):
        def string(value):
            raw = value.encode()
            return struct.pack("<Q", len(raw)) + raw
        data = b"GGUF" + struct.pack("<IQQ", 3, 0, len(entries))
        for key, value in entries:
            data += string(key)
            data += struct.pack("<I", 8 if isinstance(value, str) else 4)
            data += string(value) if isinstance(value, str) else struct.pack("<I", value)
        return data

    def test_metadata_and_nominal_catalog_matches(self):
        path = self.root / "Gemma-4-Q4_K_M.gguf"
        path.write_bytes(self.gguf([("general.architecture", "gemma"), ("general.file_type", 15),
                                    ("general.quantization_version", 2)]))
        row, = scan([path])
        self.assertEqual(row["metadata"]["architecture"], "gemma")
        self.assertEqual(row["metadata"]["quantization"], {"file_type": 15, "version": 2, "label": "Q4_K_M"})
        self.assertEqual(row["metadata"]["provenance"]["quantization.file_type"], "general.file_type")
        self.assertEqual(row["catalog_matches"][0]["id"], "gemma-4")
        self.assertEqual(row["catalog_matches"][0]["verification"], "unverified")
        self.assertNotIn("capabilities", row)
        path.write_bytes(self.gguf([]))
        row, = scan([path])
        self.assertEqual(row["metadata"]["status"], "unknown")
        self.assertIsNone(row["metadata"]["quantization"])
        for code, label in ((7, "Q8_0"), (999, None)):
            path.write_bytes(self.gguf([("general.file_type", code)]))
            row, = scan([path])
            self.assertEqual(row["metadata"]["quantization"], {"file_type": code, "label": label})

    def test_gguf_metadata_read_budget(self):
        from model_inventory import _gguf_metadata
        path = self.root / "large.gguf"
        path.write_bytes(b"GGUF" + struct.pack("<IQQQ", 3, 0, 1, 2**63))
        self.assertEqual(_gguf_metadata(path)["status"], "unreadable")
        # Metadata is complete before arbitrary tensor bytes; never inspect them.
        good = self.gguf([("general.architecture", "example")])
        path.write_bytes(good + b"tensor-data-must-not-be-read")
        with patch("model_inventory._METADATA_LIMIT", len(good)):
            self.assertEqual(_gguf_metadata(path)["architecture"], "example")
        # Recover fields seen before an unsupported type; do not invent the rest.
        data = bytearray(good)
        struct.pack_into("<Q", data, 16, 2)
        data.extend(struct.pack("<Q", 1) + b"x" + struct.pack("<I", 999))
        path.write_bytes(data)
        result = _gguf_metadata(path)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["architecture"], "example")
        self.assertIsNone(result["quantization"])

    def test_config_metadata_preserves_quantization_details(self):
        folder = self.root / "Gemma-4-4bit"
        folder.mkdir()
        (folder / "model.safetensors").write_bytes(b"fixture")
        cfg = folder / "config.json"
        cfg.write_text(json.dumps({"model_type": "gemma", "quantization": {
            "bits": 4, "group_size": 64, "mode": "affine"}}))
        row, = scan([folder])
        self.assertEqual(row["metadata"]["quantization"], {"bits": 4, "group_size": 64, "method": "affine"})
        self.assertEqual(row["metadata"]["provenance"]["quantization.bits"], "quantization.bits")
        cfg.write_text(json.dumps({"quantization_config": {"bits": True, "group_size": -1}}))
        row, = scan([folder])
        self.assertIsNone(row["metadata"]["architecture"])
        self.assertIsNone(row["metadata"]["quantization"])

    def test_selected_file_does_not_enumerate_directory(self):
        selected = self.home / "Only.gguf"
        selected.write_bytes(GGUF)
        (self.home / "Other.gguf").write_bytes(GGUF)
        (self.home / ".zsh_history").write_text("do not read")
        with patch("model_inventory.os.walk", side_effect=AssertionError), \
                patch("model_inventory.os.scandir", side_effect=AssertionError), \
                patch("model_inventory._text", side_effect=AssertionError):
            row, = scan([selected])
        self.assertEqual(row["path"], str(selected))
        self.assertTrue(row["complete"])

    def test_selected_shard_lists_only_its_group(self):
        first = self.root / "Q4-00001-of-00002.gguf"
        second = self.root / "Q4-00002-of-00002.gguf"
        for item in (first, second, self.root / "Q4.gguf",
                     self.root / "Q4-00001-of-00002.safetensors",
                     self.root / "Q5-00001-of-00002.gguf"):
            item.write_bytes(GGUF)
        (self.root / "nested").mkdir()
        (self.root / "nested/Another.gguf").write_bytes(GGUF)
        with patch("model_inventory.os.walk", side_effect=AssertionError), \
                patch("model_inventory.os.scandir", wraps=os.scandir) as scandir, \
                patch("model_inventory._text", side_effect=AssertionError):
            row, = scan([second])
            scandir.assert_called_once_with(self.root)
        self.assertEqual(row["path"], str(first))
        self.assertTrue(row["complete"])
        self.assertEqual(row["bytes"], len(GGUF) * 2)
        first.unlink()
        self.assertFalse(scan([second])[0]["complete"])

    def test_huggingface_file_and_directory_symlinks(self):
        repo = self.root / "models--unsloth--Example-GGUF"
        snap = repo / "snapshots/abc"
        blob = repo / "blobs/opaque"
        snap.mkdir(parents=True)
        blob.parent.mkdir()
        blob.write_bytes(GGUF)
        gguf = snap / "Example-Q4.gguf"
        gguf.symlink_to("../../blobs/opaque")
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "never.gguf").write_bytes(GGUF)
        (snap / "skip").symlink_to(outside, target_is_directory=True)
        (snap / "loop").symlink_to(snap, target_is_directory=True)
        for root in (self.root, snap):
            row, = scan([root])
            self.assertEqual(row["path"], str(gguf))
            self.assertIn("unsloth/Example-GGUF", row["name"])
            self.assertIn("unsloth/Example-GGUF", row["aliases"])
            self.assertTrue(row["complete"])
        blob.unlink()
        self.assertFalse(scan([self.root])[0]["complete"])
        self.assertEqual(scan([snap / "skip"]), [])

    def test_safetensors_with_index_and_shards(self):
        folder = self.root / "models--org--Model-4bit/snapshots/ab23"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        first = "model-00001-of-00002.safetensors"
        second = "model-00002-of-00002.safetensors"
        (folder / first).write_bytes(b"abc")
        self.assertFalse(scan([self.root])[0]["complete"])
        index = folder / "model.safetensors.index.json"
        index.write_text(json.dumps({"weight_map": {"a": first, "b": second}}))
        (folder / second).write_bytes(b"xyz")
        row, = scan([self.root])
        self.assertEqual(row["path"], str(folder))
        self.assertEqual(row["name"], "org/Model-4bit")
        self.assertEqual(row["bytes"], 6)
        self.assertTrue(row["complete"])
        index.write_text('{"weight_map":{"a":"../escape.safetensors"}}')
        self.assertFalse(scan([self.root])[0]["complete"])
        index.write_text("invalid")
        self.assertFalse(scan([self.root])[0]["complete"])

    def test_mlx_and_adapters(self):
        folder = self.root / "mlx-community/Example"
        folder.mkdir(parents=True)
        (folder / "config.json").write_text("{}")
        (folder / "adapter_model.safetensors").write_bytes(b"x")
        self.assertEqual(scan([self.root]), [])
        weights = folder / "model.safetensors"
        weights.touch()
        self.assertFalse(scan([self.root])[0]["complete"])
        weights.write_bytes(b"example")
        row, = scan([self.root, folder])
        self.assertEqual(row["format"], "safetensors")
        self.assertTrue(row["complete"])
        self.assertIn("mlx-community/Example", row["aliases"])
        (folder / "config.json").write_text("null")
        self.assertFalse(scan([self.root])[0]["complete"])


if __name__ == "__main__":
    unittest.main()
