"""Exercise discovery over Filegnos' real Unix socket in a temporary home."""
import argparse
from importlib.util import find_spec
import json
import os
from pathlib import Path
import pty
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import discovery
from filegnos_inventory import Filegnos, IndexCoverageError
import filegnos_setup
import model_inventory
from test import test_discovery
from test import test_model_inventory


@unittest.skipUnless(find_spec("filegnos"), "Install Filegnos to run the real socket tests")
class FilegnosIntegrationTest(unittest.TestCase):
    def test_cli_with_installed_client_and_no_server(self):
        import filegnos

        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        env = {"HOME": str(home), "PATH": str(home), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": str(Path(filegnos.__file__).resolve().parents[1])}
        clipboard = home / "clipboard"
        command = home / "pbcopy"
        command.write_text('#!/bin/sh\n/bin/cat > "$HOME/clipboard"\n')
        command.chmod(0o700)
        cli = [sys.executable, "-B", str(Path(discovery.__file__).with_name("smoa.py"))]
        for choice, args in [("n", ["install"]), ("c", ["discover", "--inventory-only", "--no-history"])]:
            with self.subTest(choice=choice):
                master, slave = pty.openpty()
                try:
                    os.write(master, (choice + "\n").encode())
                    proc = subprocess.run([*cli, *args], env=env, cwd=home, stdin=slave,
                                          capture_output=True, text=True, timeout=10)
                finally:
                    os.close(master)
                    os.close(slave)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, "")
                self.assertIn("Cannot query Filegnos", proc.stderr)
                self.assertIn(filegnos_setup.installation_prompt(), proc.stderr)
                self.assertIn("Press c to copy or n to skip.", proc.stderr)
                self.assertNotIn("SMOA SUPPORT PROMPT", proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)
                if choice == "n":
                    self.assertFalse(clipboard.exists())
                else:
                    self.assertEqual(clipboard.read_text(), filegnos_setup.installation_prompt())
                for name in (".config", ".local", ".filegnos", "mac.json", "mac.discovery.json"):
                    self.assertFalse((home / name).exists())

    def serve(self, *roots, enrich=False):
        from filegnos import Index
        from filegnos.ipc import IndexServer

        writer = self.enterContext(Index())
        for root in roots:
            writer.scan(root)
        if enrich:
            writer.enrich()
        reader = self.enterContext(Index(read_only=True))
        server = self.enterContext(IndexServer(reader))
        stop = threading.Event()
        thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
        thread.start()

        def shutdown():
            stop.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())

        self.addCleanup(shutdown)
        return writer

    def test_paged_inventory_and_excluded_subtree(self):
        fixture = test_discovery.DiscoveryTest()
        self.addCleanup(fixture.doCleanups)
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

        def inventory(*options):
            args = parser.parse_args(["discover", "--no-history", "--inventory-only",
                                      "--repo", str(fixture.repo), "--models", str(root),
                                      "--models", str(mlx), *options])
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
        fixture = test_model_inventory.InventoryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(fake_filegnos=False)
        root = fixture.root
        gguf = root / "plain.gguf"
        gguf.write_bytes(fixture.gguf([("general.architecture", "gemma"), ("general.file_type", 15),
                                       ("general.quantization_version", 2)]))
        repo = root / "models--org--Example"
        blob = repo / "blobs/opaque"
        link = repo / "snapshots/abc/named.gguf"
        blob.parent.mkdir(parents=True)
        link.parent.mkdir(parents=True)
        link.symlink_to("../../blobs/opaque")
        # Filegnos preserves the preceding fields when its tokenizer array limit is hit.
        header = bytearray(fixture.gguf([("general.architecture", "llama"), ("general.file_type", 7)]))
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

        blob.write_bytes(fixture.gguf([("general.architecture", "changed")]))
        client = Filegnos()
        rows = model_inventory.scan([root], filegnos=client)
        self.assertEqual(client.report()["metadata_reused"], 2)
        changed = next(row for row in rows if row["path"] == str(link))
        self.assertEqual(changed["metadata"]["architecture"], "changed")
        self.assertIsNone(changed["metadata"]["quantization"])
