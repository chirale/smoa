"""Retain metadata freshness regressions over a real Filegnos Unix socket."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from filegnos_inventory import Filegnos, IndexCoverageError
import model_inventory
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
class RetainedFilegnosMetadataTest(FilegnosService, unittest.TestCase):
    def test_paged_inventory_and_excluded_subtree(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}))
        root, sibling = home / "models", home / "private"
        root.mkdir()
        sibling.mkdir()
        header = gguf_header([("general.architecture", "llama")])
        (sibling / "unrelated.gguf").write_bytes(header)
        for i in range(75):
            folder = root / str(i)
            folder.mkdir()
            (folder / "extra.gguf").write_bytes(header)
        writer = self.serve(root, sibling)
        with patch("model_inventory.os.walk", side_effect=AssertionError("Unexpected walk")):
            index = Filegnos()
            rows = model_inventory.scan([root], filegnos=index)
        self.assertEqual(len(rows), 75)
        self.assertEqual(index.report()["indexed_roots"], [str(root)])
        self.assertNotIn(str(sibling), json.dumps(rows))
        writer.scan(root, exclude=[root / "0"])
        with self.assertRaisesRegex(IndexCoverageError, "excluded"):
            model_inventory.scan([root], filegnos=Filegnos())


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
