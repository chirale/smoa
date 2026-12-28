"""DwarfStar settings are model-specific, not global discovery defaults."""
import json
import unittest

import discovery
from test import test_discovery


class DwarfStarLaunchTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.model = self.fixture.home / "DS4/gguf/Mistral-5-Nano-smallest.gguf"
        self.exe = self.fixture.home / "bin/ds4-server"

    def append(self, options, model=None):
        with (self.fixture.home / ".zsh_history").open("a") as history:
            history.write(f'"{self.exe}" -m "{model or self.model}" {options}\n')

    def result(self):
        self.fixture.launch()
        return (json.loads(self.fixture.cfg.read_text())["profiles"],
                json.loads(self.fixture.report.read_text())["profiles"])

    def test_exact_model_recovers_options_without_changing_other_models(self):
        flags = ["--ssd-streaming", "--mtp", "--mtp-timing", "--ssd-streaming-cache-experts", "32GB"]
        self.append(" ".join(flags) + " --ctx 32768 --host 127.0.0.1 --port 8118")
        profiles, _ = self.result()
        command = profiles["D_M5N"]["start"]
        self.assertIn("--metal", command)
        self.assertEqual(command[command.index("--ssd-streaming"):command.index("--host")], flags)
        self.assertEqual(command[-1], "32768")
        other = profiles["D_Q4"]["start"]
        self.assertIn("--metal", other)
        self.assertNotIn("--ssd-streaming", other)
        self.assertNotIn("--mtp", other)

    def test_latest_launch_does_not_inherit_older_optimizations(self):
        self.append("--ssd-streaming --mtp --ssd-streaming-cache-experts 8")
        self.append("--ctx 16384 --port 8118")
        profiles, _ = self.result()
        self.assertNotIn("--ssd-streaming", profiles["D_M5N"]["start"])
        self.assertNotIn("--mtp", profiles["D_M5N"]["start"])

    def test_unresolved_cache_is_reported_without_replaying_partial_options(self):
        self.append('--ssd-streaming --mtp --ssd-streaming-cache-experts "$ESPERTI" --port 8118')
        profiles, report = self.result()
        self.assertNotIn("--ssd-streaming", profiles["D_M5N"]["start"])
        self.assertTrue(report["D_M5N"]["launch_notes"])
        self.assertNotIn("$ESPERTI", self.fixture.cfg.read_text() + self.fixture.report.read_text())

    def test_unresolved_model_does_not_assign_optimizations_to_guessed_weights(self):
        self.append("--ssd-streaming --mtp --ctx 16384 --port 8118", model="$MODELLO")
        profiles, report = self.result()
        self.assertNotIn("--ssd-streaming", profiles["D_M5N"]["start"])
        self.assertTrue(report["D_M5N"]["launch_notes"])

    def test_settings_from_a_different_executable_are_not_reused(self):
        hint = {"model_path": str(self.model), "exe": str(self.fixture.home / "old/ds4-server"),
                "launch_args": ["--ssd-streaming"]}
        self.assertEqual(discovery.dwarfstar_launch_hint([hint], {"path": str(self.model)}, str(self.exe)), {})

    def test_settings_from_an_unresolved_relative_executable_are_not_reused(self):
        hint = {"model_path": str(self.model), "exe": "ds4-server",
                "relative_exe": "../old/ds4-server", "launch_args": ["--mtp"]}
        self.assertEqual(discovery.dwarfstar_launch_hint([hint], {"path": str(self.model)}, str(self.exe)), {})


if __name__ == "__main__":
    unittest.main()
