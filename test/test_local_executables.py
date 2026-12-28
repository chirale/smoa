"""Synthetic home checkouts and OpenCode wrappers, without executing candidates."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import discovery
import opencode_client
from test import test_discovery


class LocalExecutablesTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def executable(self, relative):
        path = self.fixture.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 33\n")
        path.chmod(0o700)
        return path

    def test_ds4_relative_history_outside_path_finds_executable_and_weights(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        cli = self.executable("DS4/ds4")
        exe = self.executable("DS4/ds4-server")
        history = f.home / ".zsh_history"
        history.write_text(history.read_text().replace(
            'cd ~/DS4 && ./ds4-server', 'cd ~/DS4\nexec ./ds4'))
        f.launch()
        cfg = json.loads(f.cfg.read_text())
        report = json.loads(f.report.read_text())
        self.assertEqual(report["binaries"]["dwarfstar"], str(exe))
        self.assertEqual(report["executable_search"]["dwarfstar"]["candidates"], [str(cli), str(exe)])
        self.assertTrue(report["configured"])
        self.assertTrue(report["profiles"]["D_M5N"]["path_resolved_from_executable"])
        profile = cfg["profiles"]["D_M5N"]
        self.assertEqual(profile["start"][0], str(exe))
        self.assertEqual(profile["start"][2], str(f.home / "DS4/gguf/Mistral-5-Nano-smallest.gguf"))
        self.assertEqual(profile["start"][-1], "16384")

    def test_home_scan_does_not_require_history_permission(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        exe = self.executable("DS4/ds4-server")
        with patch("history_hints.collect", side_effect=AssertionError("History not authorized")):
            report = json.loads(f.launch("--no-history", "--inventory-only"))
        self.assertEqual(report["binaries"]["dwarfstar"], str(exe))
        self.assertFalse(report["matches_by_service"])
        self.assertEqual(report["profiles"]["D_M5N"]["missing"], [])

    def test_multiple_candidates_are_not_guessed_but_can_be_selected(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        first = self.executable("A/ds4-server")
        second = self.executable("B/ds4-server")
        report = json.loads(f.launch("--inventory-only"))
        self.assertIsNone(report["binaries"]["dwarfstar"])
        self.assertEqual(report["binary_hints"]["dwarfstar"], [str(first), str(second)])
        with patch("builtins.input", return_value="2"), patch("sys.stderr", io.StringIO()):
            selected, _ = discovery.find_dwarfstar(f.home, [], interactive=True)
        self.assertEqual(selected, str(second))

    def test_truncated_search_and_unknown_variant_require_confirmation(self):
        exe = self.executable("DS4/ds4-server-experimental")
        scan = {"candidates": [str(exe)], "truncated": True}
        with patch("executable_inventory.scan_dwarfstar", return_value=scan):
            self.assertIsNone(discovery.find_dwarfstar(self.fixture.home, [
                {"engine": "dwarfstar", "exe": "ds4-server-experimental"}])[0])
        with patch("builtins.input", return_value="1"), patch("sys.stderr", io.StringIO()):
            self.assertEqual(discovery.find_dwarfstar(self.fixture.home, [], interactive=True)[0], str(exe))

    def test_relative_paths_do_not_escape_home_or_assume_an_unrelated_executable(self):
        f = self.fixture
        exe = self.executable("DS4/ds4")
        outside = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "weights.gguf"
        outside.write_bytes(b"GGUF" + bytes(256))
        (exe.parent / "escape.gguf").symlink_to(outside)
        hints = [{"engine": "dwarfstar", "exe": "ds4", "relative_exe": "./ds4",
                  "relative_model_path": "escape.gguf"}]
        result = discovery.resolve_relative_history(hints, {"dwarfstar": str(exe)}, f.home)
        self.assertNotIn("model_path", result[0])
        hints[0]["relative_exe"] = "../ds4"
        result = discovery.resolve_relative_history(hints, {"dwarfstar": str(exe)}, f.home)
        self.assertNotIn("cwd", result[0])
        hints[0]["relative_exe"] = "./different-ds4"
        result = discovery.resolve_relative_history(hints, {"dwarfstar": str(exe)}, f.home)
        self.assertNotIn("cwd", result[0])

    def test_cli_and_helpers_are_not_offered_as_http_servers(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        exe = self.executable("DS4/ds4-convert")
        cli = self.executable("DS4/ds4")
        hints = [{"engine": "dwarfstar", "exe": str(path), "model_path": "model.gguf"}
                 for path in (exe, cli)]
        with patch.dict("os.environ", {"PATH": str(f.home / "bin")}):
            self.assertIsNone(discovery.binary("dwarfstar", f.home, {}, hints))
        self.assertIsNone(discovery.find_dwarfstar(f.home, hints)[0])
        with patch("builtins.input", side_effect=AssertionError("CLI must not be offered as a server")):
            self.assertIsNone(discovery.find_dwarfstar(f.home, hints, interactive=True)[0])
        with self.assertRaisesRegex(ValueError, "HTTP server"):
            discovery.binary("dwarfstar", f.home, {"dwarfstar": str(cli)})
        server = self.executable("DS4/ds4-server")
        self.assertEqual(discovery.binary("dwarfstar", f.home, {}, hints), str(server))

    def test_nested_executable_preserves_resolved_checkout_cwd(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        exe = self.executable("DS4/build/ds4-server")
        history = f.home / ".zsh_history"
        history.write_text(history.read_text().replace(
            'cd ~/DS4 && ./ds4-server', 'exec ./build/ds4'))
        f.launch()
        profile = json.loads(f.cfg.read_text())["profiles"]["D_M5N"]
        self.assertEqual(profile["start"][0], str(exe))
        self.assertEqual(profile["cwd"], str(f.home / "DS4"))
        self.assertEqual(profile["start"][-1], "16384")

    def test_stale_historical_symlink_loop_does_not_block_a_valid_server(self):
        f = self.fixture
        stale = f.home / "DS4/ds4-stale"
        stale.symlink_to(stale)
        with (f.home / ".zsh_history").open("a") as history:
            history.write('cd ~/DS4 && ./ds4-stale -m gguf/Mistral-5-Nano-smallest.gguf\n')
        f.launch()
        self.assertTrue(json.loads(f.report.read_text())["configured"])

    def test_same_line_cd_and_nested_cli_preserve_server_checkout_cwd(self):
        f = self.fixture
        (f.home / "bin/ds4-server").unlink()
        self.executable("DS4/build/ds4")
        server = self.executable("DS4/build/ds4-server")
        history = f.home / ".zsh_history"
        history.write_text(history.read_text().replace(
            'cd ~/DS4 && ./ds4-server', 'cd ~/DS4 && ./build/ds4'))
        f.launch()
        profile = json.loads(f.cfg.read_text())["profiles"]["D_M5N"]
        self.assertEqual(profile["start"][0], str(server))
        self.assertEqual(profile["cwd"], str(f.home / "DS4"))

    def test_dedicated_opencode_install_beats_path_wrapper_and_history_alias(self):
        f = self.fixture
        actual = self.executable(".opencode/bin/opencode")
        with (f.home / ".zsh_history").open("a") as history:
            history.write('alias opencode="opencode -m broken/alias"\n'
                          'opencode -m broken/alias\n'
                          '"$HOME/.opencode/bin/opencode" --model omlx/Gemma-4-4bit\n')
        f.launch()
        cfg = json.loads(f.cfg.read_text())
        profile = cfg["profiles"]["X_I2M"]
        self.assertEqual(profile["opencode_bin"], str(actual))
        command = opencode_client.command(profile, "I1", "Inspect the fixture")
        self.assertEqual(command[0], str(actual))
        self.assertEqual(command[command.index("--model") + 1], "omlx/Inkling-2-Mini-8bit")
        self.assertNotIn("broken/alias", command)
        override = self.executable("other/opencode")
        self.assertEqual(discovery.binary("opencode", f.home, {"opencode": str(override)}), str(override))

    def test_omlx_app_cli_and_custom_base_path_are_preserved(self):
        f = self.fixture
        (f.home / "bin/omlx").unlink()
        cli = self.executable("Applications/oMLX.app/Contents/MacOS/omlx-cli")
        base = f.home / "App data"
        base.mkdir()
        (base / "settings.json").write_text(json.dumps({"model": {"model_dirs": [str(f.home / "Local MLX")]}}))
        bootstrap = f.home / "Library/Application Support/oMLX/base-path"
        bootstrap.parent.mkdir(parents=True)
        bootstrap.write_text(str(base) + "\n")
        f.launch()
        profile = json.loads(f.cfg.read_text())["profiles"]["X_I2M"]["start"]
        self.assertEqual(profile[0], str(cli))
        self.assertEqual(profile[profile.index("--base-path") + 1], str(base))
        self.assertTrue(json.loads(f.report.read_text())["configured"])

    def test_stale_omlx_shim_falls_back_to_installed_app_and_gui_is_rejected(self):
        f = self.fixture
        (f.home / "bin/omlx").unlink()
        cli = self.executable("Applications/oMLX.app/Contents/MacOS/omlx-cli")
        shim = self.executable(".omlx/bin/omlx")
        shim.write_text("#!/bin/sh\nexec '/Volumes/Absent/oMLX.app/Contents/MacOS/omlx-cli' \"$@\"\n")
        gui = self.executable("Applications/oMLX.app/Contents/MacOS/oMLX")
        with patch.dict(os.environ, {"PATH": str(shim.parent) + os.pathsep + str(f.home / "bin")}):
            self.assertEqual(discovery.binary("omlx", f.home, {}), str(cli))
        with self.assertRaisesRegex(ValueError, "server CLI"):
            discovery.binary("omlx", f.home, {"omlx": str(gui)})


if __name__ == "__main__":
    unittest.main()
