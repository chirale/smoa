"""Exercise the launcher with a private home and no changes to any user service."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer
import install_state
import launcher_setup
import model_inventory
import setup_validation
import smoa
from test import test_discovery


class PrepareSetupTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.addCleanup(os.umask, os.umask(0o077))
        self.prepare = self.enterContext(patch("filegnos_setup.prepare", return_value={
            "python": sys.executable, "installed": False, "service": "reused"}))
        self.update = self.enterContext(patch("setup_index.update"))
        self.report = {"runtime_supported": False, "models": [], "engines": []}
        self.collect = self.enterContext(patch("ai_inventory.collect", return_value=self.report))
        self.display = self.enterContext(patch("ai_inventory.display"))
        self.configure = self.enterContext(patch("setup_profiles.configure", return_value=True))
        self.enterContext(patch("history_hints.collect", side_effect=AssertionError))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(redirect_stderr(io.StringIO()))
        self.stdin = self.enterContext(patch("sys.stdin", io.StringIO("y\n")))

    def invoke(self, *args):
        with patch("sys.argv", ["smoa.py", "prepare-setup", *map(str, args)]):
            return smoa.main()

    def test_inventory_runs_without_a_project_or_profile_and_passes_full_snapshot(self):
        self.assertEqual(self.invoke("--no-scan"), 0)
        self.prepare.assert_called_once_with(interactive=True)
        self.update.assert_not_called()
        self.display.assert_called_once_with(self.report, limit=20)
        self.configure.assert_not_called()
        self.assertFalse(installer.config_path().exists())
        self.assertFalse(installer.locations()[1].exists())

    def test_prepared_interpreter_gets_exact_arguments_and_propagates_exit_status(self):
        python = str(self.home / "managed python/bin/python")
        self.prepare.return_value.update(python=python, installed=True, service="started")
        args = ["--repo", "a project", "--scan", "weights & models", "--check", "test 'a b'"]
        with patch("launcher_setup.subprocess.run") as run, self.assertRaises(SystemExit) as failure:
            run.return_value.returncode = 9
            self.invoke(*args)
        self.assertEqual(failure.exception.code, 9)
        run.assert_called_once_with([python, "-B", str(smoa.ROOT / "smoa.py"), "prepare-setup",
                                     *args, "--prepared-service", "started"])
        self.update.assert_not_called()
        self.collect.assert_not_called()
        self.prepare.reset_mock()
        self.assertEqual(self.invoke(*args, "--prepared-service", "started"), 0)
        self.prepare.assert_not_called()
        self.update.assert_called_once_with([Path("weights & models")], database=None, started=True)

    def test_profile_options_and_quoted_serve_command(self):
        self.report["runtime_supported"] = True
        repo, target = self.home / "project", self.home / "my 'model'.json"
        self.invoke("--repo", repo, "--out", target, "--bin", "dwarfstar=/server",
                    "--select", "D_M5N=/file.gguf", "--route", "D_M5N=ds4/model",
                    "--opencode-config", "project.json", "--check", "make test")
        self.configure.assert_called_once_with(
            target, repo, inventory=self.report, checks=["make test"], binaries=["dwarfstar=/server"],
            selections=["D_M5N=/file.gguf"], routes=["D_M5N=ds4/model"], opencode_configs=[Path("project.json")],
            replace_draft=False, confirm_draft=launcher_setup._confirm)
        self.assertEqual(shlex.split(self.output.getvalue().splitlines()[-1]),
                         [sys.executable, "-B", str(smoa.ROOT / "smoa.py"), "serve", "--config", str(target)])

    def test_incomplete_profile_keeps_installed_inventory_command(self):
        self.report["runtime_supported"] = True
        self.configure.return_value = False
        with self.assertRaises(SystemExit) as failure:
            self.invoke("--install-cli")
        self.assertEqual(failure.exception.code, 1)
        self.assertTrue(installer.locations()[1].is_file())
        self.assertFalse(installer.config_path().exists())
        self.assertNotIn("serve --config", self.output.getvalue())

    def test_retry_avoids_existing_files_and_carries_forward_explicit_choices(self):
        self.report["runtime_supported"] = True
        self.configure.return_value = False
        target = self.home / "my profile.json"
        target.touch()
        (self.home / "my profile-2.discovery.json").touch()
        repo = self.home / "my project"
        options = ["--check", "make test", "--select", "D_M5N=/my file.gguf",
                   "--route", "D_M5N=ds4/model", "--no-scan"]
        with self.assertRaises(SystemExit):
            self.invoke("--repo", repo, "--out", target, "--replace-draft", *options)
        self.assertIs(self.configure.call_args.kwargs["replace_draft"], True)
        command = shlex.split(self.output.getvalue().splitlines()[-1])
        self.assertEqual(command[3:], ["prepare-setup", "--repo", str(repo), "--out",
                                       str(self.home / "my profile-3.json"), *options])
        self.assertFalse(launcher_setup._confirm("Replace?"))
        self.assertEqual(self.stdin.tell(), 0)

    def test_replace_draft_requires_profile_setup(self):
        for args in (["--inventory-only"], ["--from-setup", "mac.json", "--confirm-reinstall"]):
            with self.subTest(args=args), self.assertRaises(SystemExit) as failure, \
                    patch("sys.argv", ["smoa.py", "install", "--replace-draft", *args]):
                smoa.main()
            self.assertEqual(failure.exception.code, 2)
        self.prepare.assert_not_called()
        self.configure.assert_not_called()

    def test_conflicting_command_stops_before_preparation(self):
        _, wrapper = installer.locations()
        wrapper.parent.mkdir(parents=True)
        wrapper.write_bytes(b"keep")
        with self.assertRaises(installer.InstallConflict):
            self.invoke("--install-cli")
        self.assertEqual(wrapper.read_bytes(), b"keep")
        self.prepare.assert_not_called()

    def test_archived_cli_requires_separate_terminal_consent(self):
        with patch("installer.pending_reinstall", return_value=True), patch("installer.install_program") as install:
            self.invoke("--install-cli")
            self.assertEqual(self.stdin.tell(), 0)
            install.assert_not_called()
            self.stdin.isatty = lambda: True
            self.invoke("--install-cli")
            install.assert_called_once_with(*installer.locations(), fresh=True)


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
