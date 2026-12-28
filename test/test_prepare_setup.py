"""Exercise the launcher with a private home and no changes to any user service."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import shlex
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer
import smoa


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
            selections=["D_M5N=/file.gguf"], routes=["D_M5N=ds4/model"], opencode_configs=[Path("project.json")])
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
