"""Exercise the launcher with a private home and no changes to any user service."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

import installer
import install_state
import model_inventory
import setup_validation
import smoa
from test import test_discovery


class ReinstallDraftTest(unittest.TestCase):
    def test_archived_cli_and_unconfirmed_draft_are_handled_independently(self):
        fixture = test_discovery.DiscoveryTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(os.umask, os.umask(0o077))
        fixture.cfg = installer.config_path()
        fixture.cfg.parent.mkdir(parents=True, exist_ok=True)
        fixture.report = fixture.cfg.with_suffix(".discovery.json")
        fixture.providers.pop("unsloth")
        fixture.providers["ds4"]["models"] = {"mistral-5-nano-reasoner": {}}
        fixture.providers["omlx"]["models"] = {"Inkling-2-Mini-8bit": {}}
        fixture.update_config()
        gguf = fixture.home / "DS4/gguf/NemoChonk-Nano-Preview.gguf"
        mlx = fixture.home / "Local MLX/Inkling-2-Mini-8bit"
        fixture.create_gguf(gguf)
        fixture.launch("--json", "--no-history", "--select", f"D_M5N={gguf}")
        old = json.loads(fixture.report.read_text())["profiles"]["D_M5N"]
        self.assertEqual(old["selected"], str(gguf))
        self.assertIn("pair_unconfirmed", old["issues"])
        originals = {path: path.read_bytes() for path in (fixture.cfg, fixture.report)}

        dest, cli = installer.locations()
        installer.install_program(dest, cli)
        with install_state.locked():
            archive = install_state.archive(installer.inspect_installation())
        self.assertTrue(installer.pending_reinstall())
        self.assertFalse(dest.exists() or cli.exists())
        saved = {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()}

        inventory = dict(platform="macos", architecture="arm64", runtime_supported=True,
                         engines=[], models=model_inventory.scan([gguf, mlx]),
                         filegnos=dict(checkpoint_count=2, coverage_gaps=[]))
        state = dict(installed=False, service="reused", python=sys.executable)
        args = ["smoa.py", "prepare-setup", "--install-cli", "--no-scan", "--repo", str(fixture.repo)]
        answers = io.StringIO("y\ny\n")
        answers.isatty = lambda: True
        with patch("sys.argv", args), patch("sys.stdin", answers), \
                patch("filegnos_setup.prepare", return_value=state), patch("ai_inventory.collect", return_value=inventory), \
                patch("subprocess.Popen", side_effect=AssertionError), redirect_stderr(io.StringIO()) as prompts, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(smoa.main(), 0, output.getvalue())
            self.assertEqual(answers.read(), "")
            self.assertLess(prompts.getvalue().index("Install a fresh copy"),
                            prompts.getvalue().index("replace this draft"))
            self.assertIn("D_M5N", output.getvalue())
            self.assertIn("Validated replacement profiles: X_I2M", output.getvalue())
            self.assertEqual(installer.inspect_installation().status, "current")
            cfg, report, result = setup_validation.load_and_validate(fixture.cfg, fixture.report, defer_auth=True)
            self.assertTrue(result["valid"], result)
            self.assertEqual(list(cfg["profiles"]), ["X_I2M"])
            self.assertEqual(report["profiles"]["X_I2M"]["selected"], str(mlx))
            published = {p: (p.stat().st_ino, p.read_bytes()) for p in (*originals, cli)}
            with patch("builtins.input", side_effect=AssertionError("Unexpected second-run question")):
                self.assertEqual(smoa.main(), 0, output.getvalue())
        self.assertEqual(published, {p: (p.stat().st_ino, p.read_bytes()) for p in published})
        self.assertEqual(saved, {path: path.read_bytes() for path in archive.rglob("*") if path.is_file()})
        self.assertEqual({p: p.read_bytes() for p in fixture.cfg.parent.glob("*.bck")},
                         {p.with_suffix(".json.bck"): data for p, data in originals.items()})
