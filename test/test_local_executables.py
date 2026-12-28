"""Synthetic home checkouts and OpenCode wrappers, without executing candidates."""
import json
import os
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

    def test_unmounted_omlx_wrapper_is_reported_but_the_working_cli_is_selected(self):
        f = self.fixture
        shim = f.home / "bin/omlx"
        target = "/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli"
        shim.write_text(f'#!/bin/sh\nexec "{target}" "$@"\n')
        working = self.executable("fallback bin/omlx")
        with patch.dict(os.environ, {"PATH": os.pathsep.join((str(shim.parent), str(working.parent)))}):
            report = json.loads(f.launch("--inventory-only", "--no-history"))
        self.assertEqual(report["binaries"]["omlx"], str(working))
        entries = {row["command_path"]: row for row in report["installations"]["omlx"]}
        self.assertEqual(entries[str(shim)]["target_path"], target)
        self.assertEqual(entries[str(shim)]["reason"], "missing_mount_target")
        self.assertEqual(entries[str(shim)]["mount_point"], "/Volumes/SMoA-test-unmounted")
        self.assertTrue(entries[str(working)]["available"])

    def test_exact_model_recovers_options_without_changing_other_models(self):
        flags = ["--ssd-streaming", "--mtp", "--mtp-timing", "--ssd-streaming-cache-experts", "32GB"]
        f = self.fixture
        model = f.home / "DS4/gguf/Mistral-5-Nano-smallest.gguf"
        server = f.home / "bin/ds4-server"
        with (f.home / ".zsh_history").open("a") as history:
            history.write(f'"{server}" -m "{model}" {" ".join(flags)} --ctx 32768 --host 127.0.0.1 --port 8118\n')
        f.launch()
        profiles = json.loads(f.cfg.read_text())["profiles"]
        command = profiles["D_M5N"]["start"]
        self.assertIn("--metal", command)
        self.assertEqual(command[command.index("--ssd-streaming"):command.index("--host")], flags)
        self.assertEqual(command[-1], "32768")
        other = profiles["D_Q4"]["start"]
        self.assertIn("--metal", other)
        self.assertNotIn("--ssd-streaming", other)
        self.assertNotIn("--mtp", other)
