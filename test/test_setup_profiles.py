"""Exercise unattended Metal profile setup using only temporary local data."""
import contextlib
from importlib.util import find_spec
import io
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

import model_inventory
import setup_profiles
import setup_validation
import smoa
from test import test_discovery
from test.fixtures.index_service import FilegnosService


class ProfileSetupTests(unittest.TestCase):
    def setUp(self):
        fixture = self.fixture = test_discovery.DiscoveryTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.home = fixture.home
        self.target, self.details = fixture.cfg, fixture.report
        self.gguf = self.home / "DS4/gguf"
        self.mlx = self.home / "Local MLX"
        self.inventory = {"engines": [], "models": model_inventory.scan(
            [self.gguf, self.mlx, self.home / "Studio models"])}
        self.output = io.StringIO()

    def setup(self, **options):
        with contextlib.ExitStack() as stack:
            for name in ("builtins.input", "subprocess.Popen", "credential_store.resolve",
                         "local_providers.resolve_credential", "history_hints.collect",
                         "discovery.find_dwarfstar", "discovery.choose_interactive"):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            stack.enter_context(contextlib.redirect_stdout(self.output))
            stack.enter_context(patch("sys.stdin.isatty", return_value=True))
            return setup_profiles.configure(self.target, self.fixture.repo, inventory=self.inventory, **options)

    def read_pair(self):
        cfg, data, result = setup_validation.load_and_validate(self.target, self.details, defer_auth=True)
        self.assertTrue(result["valid"], result)
        return cfg, data

    def test_empty_index_gguf_requires_explicit_confirmation_of_unrelated_route(self):
        self.inventory["models"] = []
        self.fixture.providers["ds4"]["models"] = {"mistral-5-nano-reasoner": {}}
        self.fixture.update_config()
        weights = self.gguf / "NemoChonk-Nano-Preview.gguf"
        self.fixture.create_gguf(weights)
        selected = [f"D_M5N={weights}"]
        self.assertFalse(self.setup(selections=selected))
        self.assertFalse(self.target.exists() or self.details.exists())
        self.assertTrue(self.setup(selections=selected, routes=["D_M5N=ds4/mistral-5-nano-reasoner"]),
                        self.output.getvalue())
        cfg, report = self.read_pair()
        self.assertEqual(list(cfg["profiles"]), ["D_M5N"])
        self.assertEqual(report["profiles"]["D_M5N"]["match"], "manual")

    def test_missing_omlx_mount_does_not_block_an_independent_profile(self):
        wrapper = self.home / "bin/omlx"
        wrapper.write_text("#!/bin/sh\nexec '/Volumes/not-mounted/oMLX.app/Contents/MacOS/omlx-cli' \"$@\"\n")
        with patch("omlx_installation._SYSTEM_APPLICATIONS", self.home / "Applications"):
            self.assertTrue(self.setup(), self.output.getvalue())
        cfg, data = self.read_pair()
        self.assertIn("D_M5N", cfg["profiles"])
        self.assertNotIn("X_I2M", cfg["profiles"])
        self.assertNotIn("omlx", [p["engine"] for p in cfg["profiles"].values()])
        self.assertIn("missing_mount_target", [row["reason"] for row in data["installations"]["omlx"]])

    def test_discovery_draft_with_a_previous_selection_is_not_silently_replaced(self):
        self.fixture.launch("--no-history", "--select", f"D_M5N={self.gguf / 'Mistral-5-Nano-smallest.gguf'}")
        before = self.target.read_bytes(), self.details.read_bytes()
        self.inventory["models"] = [m for m in self.inventory["models"] if "Mistral" not in m["path"]]
        self.assertFalse(self.setup())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))
        self.assertIn("--replace-draft", self.output.getvalue())
        self.assertFalse(self.setup(confirm_draft=lambda question: False))
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))
        self.assertEqual(list(self.home.glob("*.bck")), [])
        self.assertTrue(self.setup(replace_draft=True, confirm_draft=lambda _: self.fail("Already authorized")))
        self.assertNotIn("D_M5N", self.read_pair()[0]["profiles"])
        for path, data in zip((self.target, self.details), before):
            backup = path.with_suffix(".json.bck")
            self.assertEqual(backup.read_bytes(), data)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)


@unittest.skipUnless(find_spec("filegnos"), "Put Filegnos on PYTHONPATH to test the setup pipeline")
class MetalSetupIntegrationTest(FilegnosService, unittest.TestCase):
    def test_serve_list_explains_detected_servers_without_profiles(self):
        fixture = test_discovery.DiscoveryTest()
        with patch.object(tempfile, "tempdir", "/tmp"):
            fixture.setUp(fake_filegnos=False)
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(os.umask, os.umask(0o077))
        fixture.providers.pop("unsloth")
        fixture.providers["ds4"]["models"] = {"mistral-5-nano-reasoner": {}}
        fixture.providers["omlx"]["models"] = {"Inkling-2-Mini-8bit": {}}
        fixture.update_config()
        fixture.create_gguf("DS4/gguf/NemoChonk-Nano-Preview.gguf")
        writer = self.serve(*(fixture.home / name for name in ("bin", "DS4", "Local MLX", "Studio models")))
        with patch("builtins.input", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            with contextlib.redirect_stdout(io.StringIO()) as setup:
                self.assertTrue(setup_profiles.configure(fixture.cfg, fixture.repo), setup.getvalue())
            roots = writer.status()["roots"]
            original = fixture.cfg.read_bytes(), fixture.report.read_bytes()
            with patch("sys.argv", ["smoa.py", "serve", "--list", "--config", str(fixture.cfg)]), \
                    contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(smoa.main(), 0)
        text = output.getvalue()
        self.assertEqual(re.findall(r"(?m)^[ \t]*\d+\) (\S+)", text), ["X_I2M"])
        for hint in ("DwarfStar", "Unsloth", "--select", "--route", "--opencode-config"):
            self.assertIn(hint, text)
        self.assertNotIn("local-secret", text)
        self.assertEqual(roots, writer.status()["roots"])
        self.assertEqual(original, (fixture.cfg.read_bytes(), fixture.report.read_bytes()))

    def test_real_empty_index_to_validated_profiles_and_repeat_without_a_scan(self):
        fixture = test_discovery.DiscoveryTest()
        # macOS limits the length of a Unix domain socket's full pathname.
        with patch.object(tempfile, "tempdir", "/tmp"):
            fixture.setUp(fake_filegnos=False)
        self.addCleanup(fixture.doCleanups)
        writer = self.serve()
        self.assertEqual(writer.status()["roots"], [])
        self.addCleanup(os.umask, os.umask(0o077))
        host = dict(platform="macos", architecture="arm64", runtime_supported=True, runtime_verified=False)
        state = dict(installed=False, service="reused", python=sys.executable)
        base = ["smoa.py", "prepare-setup", "--repo", str(fixture.repo), "--out", str(fixture.cfg)]
        scans = ["--filegnos-db", str(writer.path)]
        for folder in ("DS4", "Local MLX", "bin"):
            scans.extend(["--scan", str(fixture.home / folder)])
        with patch("ai_inventory.host", return_value=host), patch("filegnos_setup.prepare", return_value=state), \
                patch("builtins.input", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError), \
                patch("history_hints.collect", side_effect=AssertionError), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with patch("sys.argv", base + scans):
                self.assertEqual(smoa.main(), 0, output.getvalue())
            roots = writer.status()["roots"]
            original = fixture.cfg.read_bytes(), fixture.report.read_bytes()
            with patch("sys.argv", base + ["--no-scan"]):
                self.assertEqual(smoa.main(), 0, output.getvalue())
        self.assertEqual(original, (fixture.cfg.read_bytes(), fixture.report.read_bytes()))
        self.assertEqual(len(roots), 3)
        self.assertEqual(roots, writer.status()["roots"])
        self.assertEqual(output.getvalue().count("serve --config"), 2)
        cfg, data, result = setup_validation.load_and_validate(fixture.cfg, fixture.report, defer_auth=True)
        self.assertTrue(result["valid"], result)
        self.assertIn("D_M5N", cfg["profiles"])
        self.assertIn("X_I2M", cfg["profiles"])
        self.assertNotIn("U_MG15", cfg["profiles"])
        self.assertEqual(data["history_mode"], "excluded")
