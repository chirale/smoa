"""Static format matches, independent of routes and runtime verification."""
from contextlib import redirect_stdout
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import ai_inventory
import engine_inventory
from filegnos_inventory import Filegnos


class FormatTests(unittest.TestCase):
    def private_index(self):
        from filegnos import Index
        from filegnos.ipc import IndexServer

        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}))
        index = self.enterContext(Index())
        server = IndexServer(index)
        self.addCleanup(server.close)

        def request(message):
            return json.loads(server.handle(json.dumps(message).encode()))

        self.enterContext(patch("ai_inventory.Filegnos", side_effect=lambda: Filegnos(request)))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected execution")))
        return index, home

    def test_only_direct_input_containers_for_complete_standalone_weights(self):
        gguf = {"format": "gguf", "complete": True}
        tensors = {"format": "safetensors", "complete": True}
        engines = ("dwarfstar", "llama.cpp", "omlx", "mlx_lm", "unsloth", "vllm",
                   "ollama", "opencode", "splash", "unknown")
        for model, expected in ((gguf, {"dwarfstar", "llama.cpp", "unsloth"}),
                                (tensors, {"omlx", "mlx_lm", "unsloth", "vllm"})):
            self.assertEqual({e for e in engines if engine_inventory.accepts_format(e, model)}, expected)
            for change in (dict(complete=None), dict(complete=False), dict(selectable=False),
                           dict(download_status="incomplete"), dict(store="ollama"),
                           dict(role="projector"), dict(missing_config=True)):
                self.assertFalse(any(engine_inventory.accepts_format(e, {**model, **change}) for e in engines))

    def test_unavailable_servers_and_helper_commands_are_not_inference_candidates(self):
        rows = [dict(engine=name, role=role, executable=executable, selectable=selectable)
                for name, role, executable, selectable in (
                    ("dwarfstar", "cli", True, False), ("dwarfstar", "agent", True, False),
                    ("omlx", "gui", True, False), ("omlx", "server", True, False),
                    ("llama.cpp", "server", False, False), ("opencode", "client", True, True),
                    ("splash", "unclassified", True, False))]
        models = [dict(format=fmt, complete=True) for fmt in ("gguf", "safetensors")]
        engine_inventory.annotate_models(rows, models)
        self.assertTrue(all(not row["model_formats"] for row in rows))
        self.assertTrue(all(not row["format_candidates"] for row in models))

    def test_manifest_linked_weights_stay_separate_from_standalone_files(self):
        store = dict(store="ollama", format="gguf", complete=None, selectable=False)
        engines = [dict(engine="llama.cpp", role="server", executable=True, selectable=False)]
        engine_inventory.annotate_models(engines, [store])
        self.assertFalse(store["store_engine_present"])
        engines.append(dict(engine="ollama", role="cli", executable=True, selectable=False))
        engine_inventory.annotate_models(engines, [store])
        self.assertTrue(store["store_engine_present"])
        self.assertEqual(store["format_candidates"], [])

    @unittest.skipUnless(find_spec("filegnos"), "Put the Filegnos checkout on PYTHONPATH")
    def test_live_index_before_and_after_enrichment_and_refresh(self):
        index, home = self.private_index()
        root = home / "AI"
        weights = root / "Inkling"
        weights.mkdir(parents=True)
        for name in ("ds4", "ds4-server", "llama-cli", "llama-server", "omlx", "opencode",
                     "mlx_lm.server", "mlx_lm.server_v2", "mlx_lm.generate", "mlx_lm.chat",
                     "mlx_lm.convert", "splash", "unsloth", "vllm"):
            command = root / name
            command.write_text("#!/bin/sh\nexit 1\n")
            command.chmod(0o700)
        (root / "omlx").write_text('#!/bin/sh\nexec "/Volumes/missing/oMLX.app/Contents/MacOS/omlx-cli" "$@"\n')
        (root / "Nano.gguf").write_bytes(struct.pack("<4sIQQ", b"GGUF", 3, 1, 0)
                                        + struct.pack("<Q6sIQIQ", 6, b"weight", 1, 1, 0, 0) + bytes(6))
        (weights / "config.json").write_text('{"model_type":"demo","format":"mlx"}')
        header = b'{"a":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'.ljust(64)
        (weights / "model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(4))
        index.scan(root)
        for enriched in (False, True):
            if enriched:
                index.enrich()
            report = ai_inventory.collect()
            self.assertFalse(report["runtime_verified"])
            engines = {Path(row["path"]).name: row for row in report["engines"]}
            self.assertEqual(engines["mlx_lm.server_v2"]["role"], "server")
            self.assertEqual(engines["mlx_lm.chat"]["role"], "cli")
            self.assertEqual(engines["mlx_lm.generate"]["role"], "cli")
            self.assertNotIn("mlx_lm.convert", engines)
            self.assertEqual(engines["splash"]["role"], "unclassified")
            self.assertEqual(engines["omlx"]["unavailable_reason"], "missing_mount_target")
            self.assertEqual(engines["omlx"]["model_formats"], [])
            rows = {row["format"]: row for row in report["models"]}
            self.assertEqual(rows["gguf"]["format_candidates"], ["dwarfstar", "llama.cpp", "unsloth"])
            self.assertEqual(rows["safetensors"]["format_candidates"], ["mlx_lm", "unsloth", "vllm"])
            self.assertEqual(rows["safetensors"]["metadata"]["framework_claim"], "mlx")
            summary = ai_inventory.compact(report, limit=1)
            self.assertEqual(summary["models"][0]["format_candidates"], report["models"][0]["format_candidates"])
            self.assertEqual(summary["omitted"]["engines"], len(engines) - 1)
            with redirect_stdout(io.StringIO()) as output:
                ai_inventory.display(report)
            self.assertIn("format candidates: dwarfstar, llama.cpp, unsloth", output.getvalue())
            self.assertIn("declares MLX", output.getvalue())
        (root / "ds4-server").unlink()
        (weights / "config.json").write_text('{"model_type":"demo","quantization":{"bits":4}}')
        index.scan(root)
        refreshed = {row["format"]: row for row in ai_inventory.collect()["models"]}
        self.assertNotIn("dwarfstar", refreshed["gguf"]["format_candidates"])
        self.assertNotIn("framework_claim", refreshed["safetensors"]["metadata"])

    @unittest.skipUnless(find_spec("filegnos"), "Put the Filegnos checkout on PYTHONPATH")
    def test_metadata_only_store_uses_indexed_manifests_and_current_blobs_in_one_checkpoint(self):
        index, home = self.private_index()
        root = home / "store"
        manifests = root / "manifests/registry.example/team/tiny"
        manifests.mkdir(parents=True)
        blobs = root / "blobs"
        blobs.mkdir()
        header = struct.pack("<4sIQQ", b"GGUF", 3, 1, 0) + bytes(64)
        layers = []
        for letter in "abcdef":
            blob = blobs / ("sha256-" + letter * 64)
            blob.write_bytes(header if letter != "d" else bytes(128))
            kind = "projector" if letter == "b" else "model"
            layers.append({"mediaType": "application/vnd.ollama.image." + kind, "digest": "sha256:" + letter * 64})
        layers.append({"mediaType": "application/vnd.ollama.image.model", "digest": "../../elsewhere"})
        for tag in ("latest", "alias"):
            (manifests / tag).write_text(json.dumps({"layers": layers}))
        excluded = blobs / ("sha256-" + "c" * 64)
        linked = blobs / ("sha256-" + "e" * 64)
        linked.unlink()
        linked.symlink_to(blobs / ("sha256-" + "a" * 64))
        index.scan(root, exclude=[excluded])
        (blobs / ("sha256-" + "f" * 64)).write_bytes(header + bytes(8))
        before = index.status()["semantic"]
        row, = ai_inventory.collect()["models"]
        self.assertEqual(row["path"], str(blobs / ("sha256-" + "a" * 64)))
        self.assertCountEqual(row["aliases"], ["registry.example/team/tiny:alias", "registry.example/team/tiny:latest"])
        self.assertFalse(row["selectable"])
        self.assertEqual(row["format_candidates"], [])
        self.assertEqual(index.status()["semantic"], before)
        # A separate checkpoint for the manifest tree cannot authorize the
        # sibling paths, even when both trees have been indexed.
        other = home / "split"
        root.rename(other)
        index.scan(other / "manifests")
        index.scan(other / "blobs")
        self.assertEqual(ai_inventory.collect()["models"], [])
