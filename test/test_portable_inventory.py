"""Exercise the portable SMoA CLI with a real Filegnos server in a private home."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test.fixtures.index_service import FilegnosService


ROOT = Path(__file__).resolve().parents[1]
PLATFORM = {"darwin": "macos", "linux": "linux"}[sys.platform]
# A single F32 scalar with a 32-byte-aligned GGUF data section.
GGUF = (struct.pack("<4sIQQ", b"GGUF", 3, 1, 0)
        + struct.pack("<Q6sIQIQ", 6, b"weight", 1, 1, 0, 0) + bytes(6))


@unittest.skipUnless(find_spec("filegnos"), "Put the Filegnos checkout on PYTHONPATH")
class PortableInventoryTests(FilegnosService, unittest.TestCase):
    def setUp(self):
        import filegnos

        # Keep AF_UNIX addresses short on macOS.
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="sm", dir="/tmp"))).resolve()
        self.repo = self.home / "project with spaces"
        self.repo.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.assertEqual(Path.home(), self.home)
        self.env = dict(HOME=str(self.home), PATH=str(self.home / "empty-bin"), TMPDIR=str(self.home),
                        PYTHONPATH=str(Path(filegnos.__file__).resolve().parents[1]),
                        PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        self.writer = self.serve()

    def cli(self, *args):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "smoa.py"), *args],
                                cwd=self.repo, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def inventory(self):
        data = json.loads(self.cli("inventory", "--json"))
        self.assertEqual(data["platform"], PLATFORM)
        self.assertIs(data["runtime_verified"], False)
        return data

    def checkpoints(self):
        return {Path(row["path"]): (row["generation"], row["scanned_ns"])
                for row in self.writer.status()["roots"]}

    def populate(self):
        tools = self.home / "custom runtime" / "portable programs"
        tools.mkdir(parents=True)
        for name in ("ds4-server", "ollama", "llama-cli", "opencode"):
            candidate = tools / name
            candidate.write_bytes(b'#!/bin/sh\n: > "$HOME/engine-was-started"\n')
            candidate.chmod(0o700)
        store = self.home / "custom archive"
        self.tensors = store / "unusual layout" / "Tiny Tensors"
        self.tensors.mkdir(parents=True)
        self.gguf = store / "unusual layout" / "Tiny GGUF.gguf"
        self.gguf.write_bytes(GGUF)
        (self.tensors / "config.json").write_text('{"model_type":"llama"}', encoding="utf-8")
        header = b'{"weight":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'.ljust(64)
        (self.tensors / "model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(4))
        private = store / "excluded"
        private.mkdir()
        (private / "hidden.gguf").write_bytes(GGUF)
        self.writer.scan(tools)
        self.writer.scan(store, exclude=[private])
        self.writer.enrich()

    def test_filegnos_supplies_roles_with_one_query_and_smoa_decides_eligibility(self):
        import engine_inventory
        from filegnos.ipc import request
        from filegnos_inventory import Filegnos

        folder = self.home / "bin"
        for name in ("ds4-server", "ds4-agent", "ds4", "omlx-cli", "unsloth", "opencode",
                     "mlx_lm.server", "splash", "oMLX.app/Contents/MacOS/omlx"):
            program = folder / name
            program.parent.mkdir(parents=True, exist_ok=True)
            program.write_text('#!/bin/sh\n: > "$HOME/engine-was-started"\n')
            program.chmod(0o700)
        self.writer.scan(folder)
        calls = []

        def track(message):
            calls.append(message["method"])
            return request(message)

        index = Filegnos(request=track)
        for enriched in (False, True):
            if enriched:
                self.writer.enrich()
            calls.clear()
            with index.snapshot():
                rows = engine_inventory.scan(index)
            if hasattr(self.writer, "engines"):
                self.assertEqual(calls, ["capabilities", "status", "engines", "status"])
            else:
                self.assertIn("search", calls)
            self.assertEqual(len(rows), 9)
            self.assertEqual({Path(r["path"]).name for r in rows if r["selectable"]},
                             {"ds4-server", "omlx-cli", "unsloth", "opencode"})
            self.assertEqual({r["role"] for r in rows},
                             {"server", "cli", "agent", "client", "gui", "unclassified"})
            self.assertFalse((self.home / "engine-was-started").exists())

    def test_inventory_reuses_an_existing_index_outside_default_locations(self):
        self.populate()
        before = self.checkpoints()
        first = self.inventory()
        self.assertEqual(first["filegnos"]["checkpoint_count"], 2)
        self.assertEqual(first["filegnos"]["metadata_reused"], 2)
        self.assertCountEqual([row["engine"] for row in first["engines"]],
                              ["dwarfstar", "ollama", "llama.cpp", "opencode"])
        self.assertTrue(all(row["source"] == "filegnos" and row["executable"] for row in first["engines"]))
        self.assertCountEqual([Path(row["path"]) for row in first["models"]], [self.gguf, self.tensors])
        self.assertTrue(all(row["complete"] for row in first["models"]))
        # A newly copied model must not trigger an implicit rescan on repeat.
        (self.gguf.parent / "not-yet-indexed.gguf").write_bytes(GGUF)
        second = self.inventory()
        self.assertEqual(second["engines"], first["engines"])
        self.assertEqual(second["models"], first["models"])
        self.assertEqual(self.checkpoints(), before)
        self.assertFalse((self.home / "engine-was-started").exists())

    def test_install_from_an_empty_index_and_refresh_only_the_approved_tree(self):
        folder = self.home / "AI" / "ds4 nano"
        folder.mkdir(parents=True)
        server = folder / "ds4-server"
        server.write_text('#!/bin/sh\n: > "$HOME/engine-was-started"\n')
        server.chmod(0o700)
        (folder / "test.gguf").write_bytes(GGUF)
        (self.home / "private.gguf").write_bytes(GGUF)
        args = ("prepare-setup", "--inventory-only", "--install-cli", "--scan", str(folder),
                "--filegnos-db", str(self.home / ".filegnos/index.sqlite"))
        text = self.cli(*args)
        self.assertIn("format candidates: dwarfstar", text)
        self.assertEqual(set(self.checkpoints()), {folder})
        wrapper = self.home / ".local/bin/smoa"
        info = wrapper.stat()
        self.assertTrue(os.access(wrapper, os.X_OK))
        self.assertFalse((self.home / ".config/smoa/mac.json").exists())
        (folder / "test.gguf").rename(folder / "new.gguf")
        self.cli(*args)
        self.assertEqual(wrapper.stat().st_ino, info.st_ino)
        result = subprocess.run([str(wrapper), "inventory", "--json"], env=self.env, cwd=self.repo,
                                capture_output=True, text=True, timeout=30, check=True)
        row, = json.loads(result.stdout)["models"]
        self.assertEqual(Path(row["path"]), folder / "new.gguf")
        self.assertEqual(row["format_candidates"], ["dwarfstar"])
        self.assertFalse((self.home / "engine-was-started").exists())

    def test_multiple_indexed_servers_are_candidates_until_explicitly_selected(self):
        self.populate()
        extra = self.home / "second runtime"
        extra.mkdir()
        server = extra / "ds4-server"
        server.write_bytes(b"#!/bin/sh\nexit 1\n")
        server.chmod(0o700)
        self.writer.scan(extra)
        args = ("discover", "--inventory-only", "--no-history")
        report = json.loads(self.cli(*args))
        self.assertIsNone(report["binaries"]["dwarfstar"])
        self.assertEqual(len(report["binary_hints"]["dwarfstar"]), 2)
        self.assertIn(server, map(Path, report["binary_hints"]["dwarfstar"]))
        selected = json.loads(self.cli(*args, "--bin", "dwarfstar=" + str(server)))
        self.assertEqual(Path(selected["binaries"]["dwarfstar"]), server)

    def test_only_manifest_linked_ollama_weights_are_listed_as_inventory_only(self):
        store = self.home / "relocated store"
        manifest = store / "manifests/registry.example/team/tiny/latest"
        manifest.parent.mkdir(parents=True)
        (store / "blobs").mkdir()
        layers = []
        for letter, role in (("a", "model"), ("b", "projector"), ("c", None)):
            (store / "blobs" / ("sha256-" + letter * 64)).write_bytes(GGUF)
            if role:
                layers.append({"mediaType": "application/vnd.ollama.image." + role,
                               "digest": "sha256:" + letter * 64})
        manifest.write_text(json.dumps({"layers": layers}), encoding="utf-8")
        self.writer.scan(store)
        row, = self.inventory()["models"]
        self.assertEqual(row["store"], "ollama")
        self.assertEqual(row["name"], "registry.example/team/tiny:latest")
        self.assertIs(row["selectable"], False)
        self.assertEqual(row["path"], str(store / "blobs" / ("sha256-" + "a" * 64)))
        self.assertEqual(row["format_candidates"], [])

    def test_empty_index_does_not_authorize_scanning_the_home(self):
        unindexed = self.home / "Models"
        unindexed.mkdir()
        (unindexed / "new.gguf").write_bytes(GGUF)
        result = self.inventory()
        self.assertEqual(result["filegnos"]["checkpoint_count"], 0)
        self.assertEqual(result["engines"], [])
        self.assertEqual(result["models"], [])
        self.assertEqual(self.checkpoints(), {})

    def test_snapshot_links_cannot_escape_their_model_cache(self):
        root = self.home / "archive"
        repo = root / "models--team--example"
        blob = repo / "blobs" / "opaque"
        snapshot = repo / "snapshots" / "revision"
        blob.parent.mkdir(parents=True)
        snapshot.mkdir(parents=True)
        blob.write_bytes(GGUF)
        outside = self.home / "private"
        outside.write_bytes(GGUF)
        (snapshot / "linked.gguf").symlink_to("../../blobs/opaque")
        (snapshot / "outside.gguf").symlink_to(outside)
        self.writer.scan(root)
        self.writer.enrich()
        rows = {Path(row["path"]).name: row for row in self.inventory()["models"]}
        self.assertTrue(rows["linked.gguf"]["complete"])
        self.assertFalse(rows["outside.gguf"]["complete"])
        self.assertEqual(rows["outside.gguf"]["bytes"], 0)

    def test_unmounted_omlx_and_removed_server_are_not_format_candidates(self):
        self.populate()
        tools = self.home / "custom runtime" / "portable programs"
        omlx = tools / "omlx"
        omlx.write_text('#!/bin/sh\nexec "/Volumes/missing/oMLX.app/Contents/MacOS/omlx-cli" "$@"\n')
        omlx.chmod(0o700)
        self.writer.scan(tools)
        inventory = self.inventory()
        engine, = [e for e in inventory["engines"] if e["engine"] == "omlx"]
        self.assertEqual(engine["unavailable_reason"], "missing_mount_target")
        models = {row["format"]: row for row in inventory["models"]}
        self.assertNotIn("omlx", models["safetensors"]["format_candidates"])
        self.assertIn("dwarfstar", models["gguf"]["format_candidates"])

        (tools / "ds4-server").unlink()
        self.writer.scan(tools)
        gguf, = [row for row in self.inventory()["models"] if row["format"] == "gguf"]
        self.assertNotIn("dwarfstar", gguf["format_candidates"])
