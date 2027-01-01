"""Bind real Filegnos inventory to inert local profiles, without model inference."""
from __future__ import annotations

import copy
from importlib.util import find_spec
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from filegnos_inventory import FilegnosError
from smoa_temporal.catalog import bind_config, validate_payload
from test.fixtures.index_service import FilegnosService


GGUF = (struct.pack("<4sIQQ", b"GGUF", 3, 1, 0)
        + struct.pack("<Q6sIQIQ", 6, b"weight", 1, 1, 0, 0) + bytes(6))


class PayloadTests(unittest.TestCase):
    def test_reference_only_validation_does_not_read_inventory_or_credentials(self):
        profile = {"engine": "omlx", "port": 8100, "opencode_model": "local/Tiny",
                   "key_env": "PRIVATE_API_KEY", "auth_default": "omlx",
                   "opencode_auth": {"files": ["/not/read/opencode.json"], "provider": "local",
                                     "model": "Tiny", "port": 8100}}
        with patch("ai_inventory.collect", side_effect=AssertionError("queried inventory")), \
                patch("pathlib.Path.open", side_effect=AssertionError("read a credential")):
            validate_payload({"profiles": {"tiny": profile}, "brief": "A normal task."})

    def test_raw_credential_fields_and_argv_are_rejected_without_echoing_values(self):
        cases = [{"api_key": "private-value"}, {"env": {"PRIVATE_API_KEY": "private-value"}},
                 {"profiles": {"tiny": {"password": "private-value"}}},
                 {"start": ["server", "--api-key", "private-value"]},
                 {"checks": [["command", "--password=private-value"]]},
                 {"checks": [["env", "SERVICE_TOKEN=private-value", "command"]]},
                 {"checks": [["curl", "-H", "Authorization: Bearer private-value"]]},
                 {"checks": [["sh", "-c", "server --api-key private-value"]]}]
        for config in cases:
            with self.subTest(config=config):
                with self.assertRaises(ValueError) as error:
                    validate_payload(config)
                self.assertNotIn("private-value", str(error.exception))

    def test_invalid_default_route_reference_and_non_json_values_are_rejected(self):
        cases = [{"profiles": {"tiny": {"engine": "omlx", "auth_default": "private-value"}}},
                 {"key_env": "secret contents with spaces"},
                 {"opencode_auth": {"api_key": "private-value"}},
                 {"agent_timeout": float("nan")}, {"unknown": Path("/not-json")}]
        for config in cases:
            with self.subTest(config=config), self.assertRaises(ValueError):
                validate_payload(config)


@unittest.skipUnless(find_spec("filegnos"), "Install the pinned Filegnos client for inventory integration tests")
class CatalogTests(FilegnosService, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="st", dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.tools = self.home / "indexed tools"
        self.weights = self.home / "indexed weights"
        self.tools.mkdir()
        self.weights.mkdir()
        self.program("ds4-server")
        self.program("opencode")
        self.weight = self.weights / "Tiny.gguf"
        self.weight.write_bytes(GGUF)
        self.writer = self.serve(self.tools, self.weights, enrich=True)
        self.config = {
            "repository": str(self.home / "project"),
            "brief": "Preserve zero values.\nDo not change the public API.",
            "checks": [["python3", "-c", "assert True\nassert 1 == 1"]],
            "sequence": {phase: "tiny" for phase in ("I1", "P1", "M1", "I2", "P2", "M2")},
            "profiles": {"tiny": {
                "engine": "dwarfstar", "model": "Tiny", "opencode_model": "local/Tiny",
                "port": 8100, "key_env": "UNRESOLVED_TEST_SECRET",
                "start": ["ds4-server", "--metal", "-m", str(self.weight),
                          "--host", "127.0.0.1", "--port", "8100"],
            }},
        }

    def program(self, name):
        path = self.tools / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\n: > "$HOME/program-executed"\nexit 33\n')
        path.chmod(0o700)
        return path

    def tensors(self, name):
        folder = self.weights / name
        folder.mkdir(parents=True)
        (folder / "config.json").write_text('{"model_type":"llama"}')
        header = b'{"weight":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'.ljust(64)
        (folder / "model.safetensors").write_bytes(struct.pack("<Q", len(header)) + header + bytes(4))
        return folder

    def refresh(self):
        self.writer.scan(self.tools)
        self.writer.scan(self.weights)
        self.writer.enrich()

    def profile(self):
        return self.config["profiles"]["tiny"]

    def test_freezes_exact_paths_without_execution_scanning_or_credentials(self):
        original = copy.deepcopy(self.config)
        checkpoints = self.writer.status()["roots"]
        (self.home / ".zsh_history").write_text("do not read this history\n")
        with patch("os.scandir", side_effect=AssertionError("Binding walked the filesystem")):
            result = bind_config(self.config)
        self.assertEqual(self.config, original)
        self.assertEqual(result["cycles"], 2)
        self.assertEqual(result["profiles"]["tiny"]["start"][0], str(self.tools / "ds4-server"))
        self.assertEqual(result["profiles"]["tiny"]["opencode_bin"], str(self.tools / "opencode"))
        self.assertEqual(result["profiles"]["tiny"]["_binding"]["model_path"], str(self.weight))
        self.assertFalse(result["profiles"]["tiny"]["_binding"]["runtime_verified"])
        self.assertEqual(self.writer.status()["roots"], checkpoints)
        self.assertFalse((self.home / "program-executed").exists())
        result["profiles"]["tiny"]["start"].append("new-argument")
        self.assertEqual(self.config, original)

    def test_extends_second_cycle_templates_and_ignores_unused_drafts(self):
        self.config["cycles"] = 3
        self.config["fallbacks"] = {"P2": "tiny"}
        self.config["profiles"]["unused"] = {"engine": "future", "start": []}
        result = bind_config(self.config)
        self.assertEqual(result["sequence"]["P3"], "tiny")
        self.assertEqual(result["fallbacks"], {"P2": "tiny", "P3": "tiny"})
        self.assertEqual(set(result["profiles"]), {"tiny"})

    def test_explicit_executable_resolves_duplicate_basename(self):
        self.program("another/ds4-server")
        self.refresh()
        with self.assertRaisesRegex(ValueError, "one current executable"):
            bind_config(self.config)
        self.profile()["start"][0] = str(self.tools / "ds4-server")
        self.assertEqual(bind_config(self.config)["profiles"]["tiny"]["start"][0],
                         str(self.tools / "ds4-server"))

    def test_relative_engine_and_weights_need_explicit_cwd(self):
        self.profile()["start"][0] = "./ds4-server"
        with self.assertRaisesRegex(ValueError, "explicit profile cwd"):
            bind_config(self.config)
        self.profile()["cwd"] = str(self.tools)
        self.profile()["start"][3] = "../indexed weights/Tiny.gguf"
        self.assertEqual(bind_config(self.config)["profiles"]["tiny"]["model_path"], str(self.weight))

    def test_unindexed_or_stale_executable_and_client_are_rejected(self):
        unindexed = self.program("not-indexed/ds4-server")
        self.profile()["start"][0] = str(unindexed)
        with self.assertRaisesRegex(ValueError, "one current executable"):
            bind_config(self.config)
        self.profile()["start"][0] = str(self.tools / "ds4-server")
        (self.tools / "ds4-server").write_text("#!/bin/sh\nexit 1\n")
        with self.assertRaisesRegex(ValueError, "one current executable"):
            bind_config(self.config)
        self.refresh()
        (self.tools / "opencode").unlink()
        with self.assertRaisesRegex(ValueError, "opencode command"):
            bind_config(self.config)

    def test_engine_client_is_not_a_server(self):
        self.program("ds4")
        self.refresh()
        self.profile()["start"][0] = str(self.tools / "ds4")
        with self.assertRaisesRegex(ValueError, "executable server"):
            bind_config(self.config)

    def test_unindexed_and_incomplete_weights_are_rejected(self):
        unindexed = self.weights / "New.gguf"
        unindexed.write_bytes(GGUF)
        self.profile()["start"][3] = str(unindexed)
        with self.assertRaisesRegex(ValueError, "complete, selectable model"):
            bind_config(self.config)
        self.profile()["start"][3] = str(self.weight)
        self.weight.write_bytes(b"GGUF")
        with self.assertRaisesRegex(ValueError, "complete, selectable model"):
            bind_config(self.config)

    def test_incomplete_split_weights_and_conflicting_selection_are_rejected(self):
        split = self.weights / "Split-00001-of-00002.gguf"
        split.write_bytes(GGUF)
        self.refresh()
        self.profile()["start"][3] = str(split)
        with self.assertRaisesRegex(ValueError, "complete, selectable model"):
            bind_config(self.config)
        self.profile()["start"][3] = str(self.weight)
        self.profile()["model_path"] = str(split)
        with self.assertRaisesRegex(ValueError, "differs"):
            bind_config(self.config)

    def test_unsloth_legacy_path_and_omlx_model_directory_bind(self):
        self.program("unsloth")
        self.program("omlx")
        tensors = self.tensors("Nested/TinyTensors")
        self.refresh()
        profile = self.profile()
        profile.update(engine="unsloth", studio_model_path=str(self.weight),
                       start=["unsloth", "studio", "-H", "127.0.0.1", "-p", "8100"])
        self.assertEqual(bind_config(self.config)["profiles"]["tiny"]["model_path"], str(self.weight))
        profile.update(engine="omlx", model="Nested/TinyTensors",
                       start=["omlx", "serve", "--host", "127.0.0.1", "--port", "8100",
                              "--model-dir", str(self.weights)])
        self.assertEqual(bind_config(self.config)["profiles"]["tiny"]["model_path"], str(tensors))

    def test_omlx_ambiguous_leaf_name_and_wrong_format_are_rejected(self):
        self.program("omlx")
        self.tensors("a/Repeated")
        self.tensors("b/Repeated")
        self.refresh()
        self.profile().update(engine="omlx", model="Repeated",
                              start=["omlx", "serve", "--model-dir", str(self.weights)])
        with self.assertRaisesRegex(ValueError, "exactly one eligible"):
            bind_config(self.config)
        self.profile()["model"] = "Tiny"
        with self.assertRaisesRegex(ValueError, "exactly one eligible"):
            bind_config(self.config)

    def test_explicit_route_and_nonempty_checks_are_required(self):
        del self.profile()["opencode_model"]
        with self.assertRaisesRegex(ValueError, "opencode_model"):
            bind_config(self.config)
        self.profile()["opencode_model"] = "local/Tiny"
        self.config["checks"] = []
        with self.assertRaisesRegex(ValueError, "check command"):
            bind_config(self.config)

    def test_index_failure_is_not_replaced_by_filesystem_discovery(self):
        with patch("ai_inventory.collect", side_effect=FilegnosError("unavailable")):
            with self.assertRaises(FilegnosError):
                bind_config(self.config)


if __name__ == "__main__":
    unittest.main()
