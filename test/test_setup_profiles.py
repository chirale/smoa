"""Exercise unattended Metal profile setup using only temporary local data."""
import contextlib
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import discovery
import model_inventory
import setup_profiles
import setup_validation
import smoa
from test import test_discovery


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

    def test_exact_profiles_outside_catalog_and_deferred_credentials(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:LOCAL_API_KEY}"
        self.fixture.update_config()
        self.assertTrue(self.setup(), self.output.getvalue())
        cfg, data = self.read_pair()
        self.assertEqual(len(cfg["profiles"]), 5)
        self.assertIn("D_M5N", cfg["profiles"])
        self.assertIn("X_I2M", cfg["profiles"])
        self.assertIn("omlx_Gemma-4-4bit", cfg["profiles"])
        self.assertEqual(cfg["sequence"], {})
        self.assertEqual(cfg["fallbacks"], {})
        self.assertEqual(cfg["checks"], [["python3", "-m", "pytest", "-q"]])
        self.assertEqual(data["history_mode"], "excluded")
        self.assertEqual(data["authentication"], "deferred")
        self.assertFalse(data["backend_verified"])
        for path in (self.target, self.details):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("local-secret", path.read_text())
        before = self.target.read_bytes(), self.details.read_bytes()
        with patch("discovery.discover", side_effect=AssertionError):
            self.assertTrue(self.setup())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))
        self.assertEqual(list(self.home.glob("*.bck")), [])

    def test_valid_config_for_another_project_is_identified_and_preserved(self):
        self.assertTrue(self.setup(), self.output.getvalue())
        before = self.target.read_bytes(), self.details.read_bytes()
        other = self.home / "other-project"
        (other / ".git").mkdir(parents=True)
        with patch.object(self.fixture, "repo", other):
            self.assertTrue(self.setup())
        self.assertIn("different project", self.output.getvalue())
        self.assertIn("--out", self.output.getvalue())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))

    def test_only_exact_profile_survives_unconfirmed_pair_and_unused_examples(self):
        self.fixture.providers.pop("unsloth")
        self.fixture.providers["ds4"]["models"] = {"mistral-5-nano-reasoner": {}}
        self.fixture.providers["omlx"]["models"] = {"Inkling-2-Mini-8bit": {}}
        self.fixture.update_config()
        weights = self.gguf / "NemoChonk-Nano-Preview.gguf"
        self.fixture.create_gguf(weights)
        self.inventory["models"] = model_inventory.scan([self.mlx, weights])
        self.target.with_suffix(".credentials.json").write_text(json.dumps({
            "schema": "smoa-credential-defaults-v1", "defaults": [
                {"engine": "omlx", "port": 11436, "state": "unverified", "default": "omlx"}]}))
        self.assertTrue(self.setup(), self.output.getvalue())
        cfg, report = self.read_pair()
        self.assertEqual(list(report["profiles"]), ["X_I2M"])
        self.assertEqual(cfg["profiles"]["X_I2M"]["auth_default"], "omlx")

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

    def test_duplicate_weights_and_routes_are_not_resolved_by_order(self):
        self.fixture.providers = {"ds4": self.fixture.providers["ds4"]}
        self.fixture.providers["ds4"]["models"]["another"] = {"modelID": "Mistral-5-Nano-smallest"}
        self.fixture.update_config()
        row = next(model for model in self.inventory["models"] if "Qwen4" in model["name"])
        self.inventory["models"].append(dict(row, path=str(self.home / Path(row["path"]).name)))
        self.assertFalse(self.setup())
        self.assertFalse(self.target.exists() or self.details.exists())
        self.assertIn("Ambiguous weights", self.output.getvalue())
        self.assertIn("Multiple routes", self.output.getvalue())

    def test_incomplete_weights_never_become_profiles(self):
        self.inventory["models"] = [dict(model, complete=False) for model in self.inventory["models"]]
        self.assertFalse(self.setup())
        self.assertFalse(self.target.exists() or self.details.exists())

    def test_missing_omlx_mount_does_not_block_an_independent_profile(self):
        wrapper = self.home / "bin/omlx"
        wrapper.write_text("#!/bin/sh\nexec '/Volumes/not-mounted/oMLX.app/Contents/MacOS/omlx-cli' \"$@\"\n")
        with patch("omlx_installation._SYSTEM_APPLICATIONS", self.home / "Applications"):
            self.fixture.launch("--no-history")
            self.assertTrue(self.setup(), self.output.getvalue())
        cfg, data = self.read_pair()
        self.assertIn("D_M5N", cfg["profiles"])
        self.assertNotIn("X_I2M", cfg["profiles"])
        self.assertNotIn("omlx", [p["engine"] for p in cfg["profiles"].values()])
        self.assertIn("missing_mount_target", [row["reason"] for row in data["installations"]["omlx"]])

    def test_project_check_is_required_and_an_explicit_command_is_never_run(self):
        (self.fixture.repo / "tests/test_entries.py").unlink()
        self.assertFalse(self.setup())
        self.assertIn("--check", self.output.getvalue())
        self.assertFalse(self.target.exists() or self.details.exists())
        self.assertTrue(self.setup(checks=["make 'test all'"]), self.output.getvalue())
        self.assertEqual(self.read_pair()[0]["checks"], [["make", "test all"]])

    def test_only_a_recognized_unittest_command_can_supply_the_missing_check(self):
        tests = self.fixture.repo / "test"
        (self.fixture.repo / "tests").rename(tests)
        (tests / "__init__.py").touch()
        readme = self.fixture.repo / "README.md"
        readme.write_text("python3 -m unittest discover && echo untrusted")
        self.assertFalse(self.setup())
        readme.write_text("Run `python3 -B -m unittest discover -v` in the project.")
        self.assertTrue(self.setup(), self.output.getvalue())
        self.assertEqual(self.read_pair()[0]["checks"], [["python3", "-B", "-m", "unittest", "discover"]])

    def test_recognized_scaffold_is_migrated_with_both_backups(self):
        self.target.write_text(json.dumps({"_setup": {"state": "awaiting_agent", "schema": "smoa-scaffold-v1"},
                                           "profiles": {"CHANGE_PROFILE": {"engine": "CHANGE_ENGINE"}}}))
        self.details.write_text(json.dumps({"kind": "smoa-scaffold-v1", "configured": False}))
        originals = {path: path.read_bytes() for path in (self.target, self.details)}
        self.assertTrue(self.setup(), self.output.getvalue())
        self.read_pair()
        for path, before in originals.items():
            self.assertEqual(path.with_suffix(".json.bck").read_bytes(), before)

    def test_discovery_draft_with_a_previous_selection_is_not_silently_replaced(self):
        self.fixture.launch("--no-history", "--select", f"D_M5N={self.gguf / 'Mistral-5-Nano-smallest.gguf'}")
        before = self.target.read_bytes(), self.details.read_bytes()
        self.inventory["models"] = [m for m in self.inventory["models"] if "Mistral" not in m["path"]]
        self.assertFalse(self.setup())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))
        self.assertIn("previous selection", self.output.getvalue())

    def test_placeholder_weights_do_not_authorize_replacing_an_explicit_server(self):
        custom = self.home / "custom/ds4-server"
        custom.parent.mkdir()
        custom.write_text("#!/bin/sh\nexit 33\n")
        custom.chmod(0o700)
        self.fixture.launch("--no-history", "--bin", f"dwarfstar={custom}")
        before = self.target.read_bytes(), self.details.read_bytes()
        self.assertFalse(self.setup())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))
        self.assertTrue(self.setup(binaries=[f"dwarfstar={custom}"]), self.output.getvalue())
        self.assertEqual(self.read_pair()[0]["profiles"]["D_M5N"]["start"][0], str(custom))

    def test_placeholder_weights_do_not_authorize_discarding_custom_launch_options(self):
        self.fixture.launch("--no-history")
        cfg = json.loads(self.target.read_text())
        cfg["profiles"]["D_M5N"]["start"].append("--mtp")
        self.target.write_text(json.dumps(cfg))
        before = self.target.read_bytes(), self.details.read_bytes()
        self.assertFalse(self.setup())
        self.assertEqual(before, (self.target.read_bytes(), self.details.read_bytes()))

    def test_unrecognized_or_orphaned_files_are_preserved(self):
        self.target.write_text("invalid")
        self.assertFalse(self.setup())
        self.assertFalse(self.details.exists())
        self.details.write_text("{}")
        self.assertFalse(self.setup())
        self.assertEqual(self.target.read_text(), "invalid")
        self.assertEqual(self.details.read_text(), "{}")

    def test_concurrent_change_between_inventory_and_publication_is_preserved(self):
        self.fixture.launch("--no-history")
        original = self.target.read_bytes()
        real = discovery.discover

        def change_report(args):
            self.details.write_text("new report")
            return real(args)

        with patch("discovery.discover", side_effect=change_report):
            self.assertFalse(self.setup())
        self.assertIn("changed", self.output.getvalue())
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(self.details.read_text(), "new report")
        self.assertEqual(list(self.home.glob("*.bck")), [])


@unittest.skipUnless(find_spec("filegnos"), "Put Filegnos on PYTHONPATH to test the setup pipeline")
class MetalSetupIntegrationTest(unittest.TestCase):
    def test_real_empty_index_to_validated_profiles_and_repeat_without_a_scan(self):
        from test import test_filegnos_integration

        fixture = test_discovery.DiscoveryTest()
        # macOS limits the length of a Unix domain socket's full pathname.
        with patch.object(tempfile, "tempdir", "/tmp"):
            fixture.setUp(fake_filegnos=False)
        self.addCleanup(fixture.doCleanups)
        service = test_filegnos_integration.FilegnosIntegrationTest()
        self.addCleanup(service.doCleanups)
        writer = service.serve()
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
