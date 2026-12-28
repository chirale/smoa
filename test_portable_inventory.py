"""Exercise the portable SMoA CLI with a real Filegnos server in a private home."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent
PLATFORM = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
# A single F32 scalar with a 32-byte-aligned GGUF data section.
GGUF = (struct.pack("<4sIQQ", b"GGUF", 3, 1, 0)
        + struct.pack("<Q6sIQIQ", 6, b"weight", 1, 1, 0, 0) + bytes(6))


@unittest.skipUnless(find_spec("filegnos"), "Put the Filegnos checkout on PYTHONPATH")
class PortableInventoryTests(unittest.TestCase):
    def setUp(self):
        import filegnos
        from filegnos import Index
        from filegnos.ipc import IndexServer

        # Keep AF_UNIX addresses short on macOS and native Windows runners.
        base = os.environ.get("RUNNER_TEMP") if os.name == "nt" else "/tmp"
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(
            prefix="sm", dir=base))).resolve()
        self.repo = self.home / "project with spaces"
        self.repo.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}))
        self.assertEqual(Path.home(), self.home)
        self.env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")
                    if key in os.environ}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home), PATH=str(self.home / "empty-bin"),
                        PYTHONPATH=str(Path(filegnos.__file__).resolve().parents[1]),
                        PYTHONNOUSERSITE="1", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                        TEMP=str(self.home), TMP=str(self.home), TMPDIR=str(self.home))
        self.writer = self.enterContext(Index())
        reader = self.enterContext(Index(read_only=True))
        server = self.enterContext(IndexServer(reader))
        stop = threading.Event()
        thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
        thread.start()

        def shutdown():
            stop.set()
            thread.join(5)
            self.assertFalse(thread.is_alive())

        self.addCleanup(shutdown)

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
        suffix = ".exe" if os.name == "nt" else ""
        for name in ("ds4-server", "ollama", "llama-cli", "opencode"):
            candidate = tools / (name + suffix)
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

    def test_prepare_setup_uses_the_running_service_before_prompt_handoff(self):
        self.populate()
        before = self.checkpoints()
        self.cli("filegnos-check")  # Require the supplied client and live endpoint before preparation.
        launcher = ROOT / {"macos": "install_prompt.zsh", "linux": "install_prompt.sh",
                           "windows": "install_prompt.ps1"}[PLATFORM]
        text = self.cli("prepare-setup", "--repo", str(self.repo), "--launcher", str(launcher))
        summary, prompt = text.split("--- BEGIN SMOA SETUP PROMPT ---", 1)
        self.assertIn("service reused", summary)
        self.assertNotIn("copied to the clipboard", text)
        self.assertIn("SMoA inventory", summary)
        self.assertIn("ds4-server", summary.lower())
        self.assertIn(self.gguf.name.lower(), summary.lower())
        prompt = prompt.split("--- END SMOA SETUP PROMPT ---", 1)[0]
        self.assertNotIn(self.gguf.name.lower(), prompt.lower())
        context = json.loads(prompt[prompt.index("\n{"):])
        self.assertEqual(context["filegnos_prepare_argv"][-1], "filegnos-prepare")
        if PLATFORM == "macos" and platform.machine().lower() in {"arm64", "aarch64"}:
            self.assertIn("discover", context["inventory_argv"])
            self.assertIn("--inventory-only", context["inventory_argv"])
            self.assertIn("--no-history", context["inventory_argv"])
        else:
            self.assertIn("inventory", context["inventory_argv"])
            self.assertNotIn("serve_argv", context)
        self.assertEqual(self.checkpoints(), before)
        self.assertFalse((self.home / ".local/share/smoa/filegnos-venv").exists())
        self.assertFalse((self.home / "engine-was-started").exists())

    def test_discovery_uses_the_same_index_with_an_unindexed_default_directory(self):
        self.populate()
        default = self.home / "Models"
        default.mkdir()
        (default / "unindexed.gguf").write_bytes(GGUF)
        before = self.checkpoints()
        args = ("discover", "--inventory-only", "--no-history")
        report = json.loads(self.cli(*args))
        self.assertEqual(report["platform"], PLATFORM)
        self.assertIsNone(report["backend"])
        for engine, name in (("dwarfstar", "ds4-server"), ("opencode", "opencode")):
            self.assertEqual(Path(report["binaries"][engine]).stem.lower(), name)
        self.assertCountEqual([Path(row["path"]) for row in report["models"]], [self.gguf, self.tensors])
        self.assertIn({"path": str(default), "reason": "not_indexed"}, report["filegnos"]["coverage_gaps"])
        summary = json.loads(self.cli(*args, "--summary"))
        self.assertEqual(summary["totals"]["engines"], 4)
        self.assertEqual(summary["totals"]["models"], 2)
        self.assertEqual(summary["host"]["platform"], PLATFORM)
        # A selected file must not add the whole archive to this query.
        selected = json.loads(self.cli(*args, "--select", "D_Q4=" + str(self.gguf)))
        self.assertEqual([Path(row["path"]) for row in selected["models"]], [self.gguf])
        self.assertEqual(self.checkpoints(), before)
        self.assertFalse((self.repo / "mac.json").exists())

    def test_multiple_indexed_servers_are_candidates_until_explicitly_selected(self):
        self.populate()
        extra = self.home / "second runtime"
        extra.mkdir()
        server = extra / ("ds4-server.exe" if os.name == "nt" else "ds4-server")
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
        self.writer.enrich()
        row, = self.inventory()["models"]
        self.assertEqual(row["store"], "ollama")
        self.assertEqual(row["name"], "registry.example/team/tiny:latest")
        self.assertIs(row["selectable"], False)

    def test_empty_index_does_not_authorize_scanning_the_home(self):
        unindexed = self.home / "Models"
        unindexed.mkdir()
        (unindexed / "new.gguf").write_bytes(GGUF)
        result = self.inventory()
        self.assertEqual(result["filegnos"]["checkpoint_count"], 0)
        self.assertEqual(result["engines"], [])
        self.assertEqual(result["models"], [])
        self.assertEqual(self.checkpoints(), {})

    def test_safetensors_without_configuration_remain_visible_but_unselectable(self):
        self.populate()
        (self.tensors / "config.json").unlink()
        self.writer.scan(self.home / "custom archive")
        row, = [r for r in self.inventory()["models"] if r["format"] == "safetensors"]
        self.assertTrue(row["missing_config"])
        self.assertFalse(row["complete"])
        self.assertFalse(row["selectable"])

    def test_summary_bounds_display_without_truncating_the_index_queries(self):
        root = self.home / "large collection"
        for i in range(35):
            folder = root / str(i)
            folder.mkdir(parents=True)
            program = folder / ("ollama.exe" if os.name == "nt" else "ollama")
            program.write_bytes(b"#!/bin/sh\nexit 1\n")
            program.chmod(0o700)
            (folder / "test.gguf").write_bytes(GGUF)
        self.writer.scan(root)
        summary = json.loads(self.cli("inventory", "--json", "--summary"))
        for key in ("engines", "models"):
            self.assertEqual(len(summary[key]), 20)
            self.assertEqual(summary["totals"][key], 35)
            self.assertEqual(summary["omitted"][key], 15)
        self.assertNotIn("indexed_roots", summary["filegnos"])

    @unittest.skipUnless(os.name == "posix", "Windows symlinks may require developer mode")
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
