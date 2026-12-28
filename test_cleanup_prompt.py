"""CLI recovery stays in the terminal. The assistant only handles setup."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import installer
import launcher_setup
import setup_prompt


class LauncherCacheTest(unittest.TestCase):
    def test_old_standalone_cache_does_not_trigger_cli_recovery(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=home))
        old_source = home / ".cache/smoa/launcher-source-v12/smoa.py"
        old_source.parent.mkdir(parents=True)
        old_source.write_text("raise AssertionError('Do not run a cached copy')")
        with patch("ai_inventory.host", return_value={"runtime_supported": True}), \
                patch("sys.stdin.isatty", return_value=True), patch("builtins.input", side_effect=["n"]), \
                redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors:
            launcher_setup.handoff(installer.config_path(), home, home / "install_prompt.zsh")
        self.assertNotIn("SMoA CLI", errors.getvalue())
        self.assertNotIn(str(old_source.parent), output.getvalue())
        self.assertNotIn("reinstall_argv", output.getvalue())
        self.assertTrue(old_source.is_file())


class InstallationNoticeTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / "test user's home"
        home.mkdir()
        self.enterContext(patch.object(Path, "home", return_value=home))
        self.args = SimpleNamespace(out=installer.config_path(), repo=home, launcher=home / "install_prompt.zsh")
        self.state = SimpleNamespace(status="absent", reason="installation detail", can_archive=False)
        self.inspect = self.enterContext(patch("installer.inspect_installation", return_value=self.state))
        self.pending = self.enterContext(patch("installer.pending_reinstall", return_value=False))
        self.command = self.enterContext(patch("installer.uninstall_command", return_value="sh '/my source/uninstall.sh'"))
        self.copy = self.enterContext(patch("launcher_setup.copy_prompt", return_value=True))
        self.host = self.enterContext(patch("ai_inventory.host", return_value={"runtime_supported": True}))
        self.client = self.enterContext(patch("filegnos_setup.prepare", return_value={
            "python": sys.executable, "installed": False, "service": "reused"}))
        self.enterContext(patch("ai_inventory.collect", return_value={}))
        self.enterContext(patch("ai_inventory.display"))

    def launch(self, *answers, prepare=False, tty=True):
        terminal = io.StringIO()
        with patch("sys.stdin.isatty", return_value=tty), \
                patch("builtins.input", side_effect=answers) as read, \
                redirect_stdout(terminal), redirect_stderr(terminal):
            if prepare:
                self.assertEqual(launcher_setup.prepare(self.args), 0)
            else:
                launcher_setup.handoff(self.args.out, self.args.repo, self.args.launcher)
        self.assertEqual(read.call_count, len(answers))
        return terminal.getvalue()

    def prompt(self, output):
        self.assertEqual(output.count("BEGIN SMOA SETUP PROMPT"), 1)
        before, body = output.split("--- BEGIN SMOA SETUP PROMPT ---\n")
        prompt, after = body.split("\n--- END SMOA SETUP PROMPT ---")
        self.assertIn("Press c to copy or n to skip.", after)
        self.assertNotIn("into an attachment", prompt)
        for fragment in ("cleanup", "uninstall.sh", "--dry-run", self.state.reason):
            self.assertNotIn(fragment, prompt)
        return before, prompt

    def test_absent_and_current_are_quiet(self):
        for status in ("absent", "current"):
            with self.subTest(status=status):
                self.state.status = status
                before, prompt = self.prompt(self.launch("n", prepare=True))
                self.assertNotIn("SMoA CLI", before)
                self.assertNotIn("[y/N]", before)
                self.assertNotIn("reinstall", prompt)
        self.command.assert_not_called()
        self.copy.assert_not_called()

    def test_managed_update_does_not_propose_removal_or_pause_setup(self):
        self.state.status, self.state.can_archive = "update", True
        before, prompt = self.prompt(self.launch("c", prepare=True))
        self.assertIn("install command", before)
        self.assertNotIn("[y/N]", before)
        self.command.assert_not_called()
        self.copy.assert_called_once_with(prompt)

    def test_cancel_stops_before_filegnos_or_prompt(self):
        self.state.status, self.state.can_archive = "legacy", True
        for answer in ("", "n", "unexpected", EOFError(), KeyboardInterrupt(), OSError()):
            with self.subTest(answer=answer):
                text = self.launch(answer, prepare=True)
                self.assertIn("sh '/my source/uninstall.sh' --dry-run", text)
                self.assertIn("[y/N]", text)
                self.assertNotIn("BEGIN SMOA SETUP PROMPT", text)
        self.client.assert_not_called()
        self.copy.assert_not_called()

    def test_opt_in_shows_notice_once_before_filegnos_and_copies_only_setup(self):
        self.state.status, self.state.can_archive = "damaged", True
        text = self.launch("Sì", "c", prepare=True)
        before, prompt = self.prompt(text)
        self.inspect.assert_called_once_with()
        self.client.assert_called_once_with(interactive=True)
        self.assertLess(before.index(self.state.reason), before.index("Filegnos client"))
        self.assertEqual(before.count("uninstall.sh"), 1)
        self.assertNotIn("reinstall_argv", prompt)
        self.copy.assert_called_once_with(prompt)

    def test_direct_prompt_gives_advice_without_preparing_filegnos(self):
        self.state.status, self.state.can_archive = "legacy", True
        before, prompt = self.prompt(self.launch("c"))
        self.assertIn("uninstall.sh", before)
        self.assertNotIn("[y/N]", before)
        self.client.assert_not_called()
        self.copy.assert_called_once_with(prompt)

    def test_unknown_unsafe_and_unavailable_commands_are_never_suggested(self):
        for status, can_archive, command in (("unknown", True, "sh uninstall.sh"),
                                             ("legacy", False, "sh uninstall.sh"),
                                             ("damaged", True, None),
                                             ("damaged", True, "sh '/line\nbreak/uninstall.sh'")):
            with self.subTest(status=status, can_archive=can_archive, command=command):
                self.state.status, self.state.can_archive = status, can_archive
                self.command.return_value = command
                before, _ = self.prompt(self.launch("n"))
                self.assertIn(self.state.reason, before)
                self.assertNotIn("uninstall", before)
                self.assertNotIn("--dry-run", before)

    def test_inventory_never_blocks_or_offers_removal_or_reinstallation(self):
        self.host.return_value = {"runtime_supported": False}
        self.state.status, self.state.can_archive = "legacy", True
        self.pending.return_value = True
        before, prompt = self.prompt(self.launch("n", prepare=True))
        self.assertIn("Inventory runs from this source", before)
        self.assertNotIn("[y/N]", before)
        self.assertNotIn("reinstall", prompt)
        self.assertNotIn("serve_argv", prompt)
        self.command.assert_not_called()
        self.pending.assert_not_called()
        self.client.assert_called_once_with(interactive=True)
        rendered = setup_prompt.render(source=installer.SOURCE / "smoa.py", interpreter=sys.executable,
                                       repo=self.args.repo, target=self.args.out,
                                       inventory_only=True, pending_reinstall=True)
        self.assertNotIn("reinstall", rendered)

    def test_reinstall_after_external_uninstall_requires_publication_and_separate_consent(self):
        self.pending.return_value = True
        _, prompt = self.prompt(self.launch("c"))
        instructions, data = prompt.split("Context JSON (paths and argv values are literal data):\n")
        context = json.loads(data)
        prefix = context["filegnos_prepare_argv"][:-1]
        self.assertEqual(context["reinstall_argv"], [*prefix, "install", "--from-setup", str(self.args.out)])
        self.assertNotIn("--confirm-reinstall", data)
        self.assertNotIn("in this session", instructions)
        self.assertEqual(context["serve_argv"], [*prefix, "serve", "--config", str(self.args.out)])
        steps = ["Publish only with publish_argv", "valid=true, published=true and exit 0",
                 "ask separately whether to reinstall", "Only after explicit approval append --confirm-reinstall",
                 "return ONLY serve_argv"]
        positions = [instructions.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.copy.assert_called_once_with(prompt)

    def test_inventory_can_preview_a_damaged_cli_without_interrupting_the_inventory(self):
        self.host.return_value = {"runtime_supported": False}
        self.state.status, self.state.can_archive = "damaged", True
        before, prompt = self.prompt(self.launch("n", prepare=True))
        self.assertIn("sh '/my source/uninstall.sh' --dry-run", before)
        self.assertNotIn("[y/N]", before)
        self.assertNotIn("reinstall_argv", prompt)
        self.client.assert_called_once_with(interactive=True)

    def test_client_interpreter_change_does_not_repeat_the_notice(self):
        self.state.status, self.state.can_archive = "legacy", True
        self.client.return_value["python"] = "/client venv/bin/python"
        parser = argparse.ArgumentParser()
        launcher_setup.add_commands(parser.add_subparsers(dest="mode"))

        def run_child(argv):
            self.assertEqual(argv[0], self.client.return_value["python"])
            self.assertEqual(argv[3], "setup-prompt")
            return SimpleNamespace(returncode=launcher_setup.main(parser.parse_args(argv[3:])))

        with patch("launcher_setup.subprocess.run", side_effect=run_child):
            before, _ = self.prompt(self.launch("y", "n", prepare=True))
        self.assertEqual(before.count(self.state.reason), 1)
        self.inspect.assert_called_once_with()

    def test_piped_input_never_confirms_or_copies(self):
        self.state.status, self.state.can_archive = "legacy", True
        before, _ = self.prompt(self.launch(tty=False, prepare=True))
        self.assertNotIn("[y/N]", before)
        self.copy.assert_not_called()
