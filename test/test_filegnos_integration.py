"""Exercise discovery over Filegnos' real Unix socket in a temporary home."""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import discovery
from filegnos_inventory import Filegnos, IndexCoverageError
import model_inventory
from test import test_discovery
from test.fixtures.index_service import FilegnosService


def gguf_header(entries):
    def string(value):
        raw = value.encode()
        return struct.pack("<Q", len(raw)) + raw
    data = b"GGUF" + struct.pack("<IQQ", 3, 0, len(entries))
    for key, value in entries:
        data += string(key)
        data += struct.pack("<I", 8 if isinstance(value, str) else 4)
        data += string(value) if isinstance(value, str) else struct.pack("<I", value)
    return data


@unittest.skipUnless(find_spec("filegnos"), "Install Filegnos to run the real socket tests")
class FilegnosIntegrationTest(FilegnosService, unittest.TestCase):
    def test_paged_inventory_and_excluded_subtree(self):
        fixture = test_discovery.DiscoveryTest()
        self.addCleanup(fixture.doCleanups)
        with patch.object(tempfile, "tempdir", "/tmp"):
            fixture.setUp(fake_filegnos=False)
        root = fixture.home / "DS4"
        mlx = fixture.home / "Local MLX"
        sibling = fixture.home / "DS4-private"
        sibling.mkdir()
        fixture.create_gguf(sibling / "unrelated.gguf")
        # Distinct folders ensure re-listing one folder cannot hide a missed page.
        for i in range(75):
            folder = root / str(i)
            folder.mkdir()
            fixture.create_gguf(folder / "extra.gguf")

        parser = argparse.ArgumentParser()
        discovery.add_command(parser.add_subparsers())

        def inventory():
            args = parser.parse_args(["discover", "--no-history", "--inventory-only",
                                      "--repo", str(fixture.repo), "--models", str(root),
                                      "--models", str(mlx)])
            return discovery.discover(args)[1]

        writer = self.serve(root, mlx, sibling)
        with patch("model_inventory.os.walk", side_effect=AssertionError("Unexpected walk")):
            report = inventory()
        self.assertCountEqual(report["filegnos"]["indexed_roots"], [str(root), str(mlx)])
        self.assertEqual(len(report["models"]), 79)
        self.assertIn("selected", report["profiles"]["D_M5N"])
        self.assertNotIn(str(sibling), json.dumps(report))

        # Filegnos still reports complete coverage when exclusions are intentional.
        writer.scan(root, exclude=[root / "gguf"])
        with self.assertRaisesRegex(IndexCoverageError, "excluded"):
            inventory()

    def test_enriched_headers_and_changed_blob(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}, clear=True))
        root = home / "models"
        root.mkdir()
        gguf = root / "plain.gguf"
        gguf.write_bytes(gguf_header([("general.architecture", "gemma"), ("general.file_type", 15),
                                     ("general.quantization_version", 2)]))
        repo = root / "models--org--Example"
        blob = repo / "blobs/opaque"
        link = repo / "snapshots/abc/named.gguf"
        blob.parent.mkdir(parents=True)
        link.parent.mkdir(parents=True)
        link.symlink_to("../../blobs/opaque")
        # Filegnos preserves the preceding fields when its tokenizer array limit is hit.
        header = bytearray(gguf_header([("general.architecture", "llama"), ("general.file_type", 7)]))
        struct.pack_into("<QQ", header, 8, 1, 3)
        key = b"tokenizer.ggml.scores"
        blob.write_bytes(header + struct.pack("<Q", len(key)) + key
                         + struct.pack("<IIQ", 9, 6, 100001) + bytes(4 * 100001))
        mlx = root / "mlx"
        mlx.mkdir()
        (mlx / "config.json").write_text('{"model_type":"gemma","quantization":{"bits":4}}')
        (mlx / "model.safetensors").write_bytes(struct.pack("<Q", 2) + b"{}")
        writer = self.serve(root, enrich=True)
        self.assertIn("limit:metadata_array_budget_exceeded", writer.get(blob)["evidence"])
        original_open = Path.open

        def guard(path, *args, **kwargs):
            self.assertFalse(path.is_relative_to(root), f"Unexpected content read of {path}")
            return original_open(path, *args, **kwargs)

        client = Filegnos()
        with patch.object(Path, "open", guard):
            rows = model_inventory.scan([root], filegnos=client)
        self.assertEqual(client.report()["metadata_reused"], 3)
        self.assertTrue(all(row["complete"] for row in rows))
        meta = {Path(row["path"]): row["metadata"] for row in rows}
        self.assertEqual(meta[gguf]["architecture"], "gemma")
        self.assertEqual(meta[gguf]["quantization"], {"file_type": 15, "label": "Q4_K_M"})
        self.assertEqual(meta[link]["status"], "partial")
        self.assertEqual(meta[link]["architecture"], "llama")
        self.assertEqual(meta[link]["quantization"], {"file_type": 7, "label": "Q8_0"})
        self.assertEqual(meta[mlx]["architecture"], "gemma")
        self.assertEqual(meta[mlx]["quantization"], {"bits": 4})

        blob.write_bytes(gguf_header([("general.architecture", "changed")]))
        client = Filegnos()
        rows = model_inventory.scan([root], filegnos=client)
        self.assertEqual(client.report()["metadata_reused"], 2)
        changed = next(row for row in rows if row["path"] == str(link))
        self.assertEqual(changed["metadata"]["architecture"], "changed")
        self.assertIsNone(changed["metadata"]["quantization"])
