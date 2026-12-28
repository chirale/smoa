"""Use a private home and a simulated clipboard for the optional cleanup offer."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import installer
import launcher_setup
import setup_prompt


class CleanupPromptTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "test user's home"
        self.home.mkdir()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.cache = self.home / ".cache/smoa"
        self.dest, self.command = installer.locations()
        self.config = installer.config_path()

    def make_copy(self, directory, code=b"old build"):
        directory.mkdir(parents=True)
        (directory / "smoa.py").write_bytes(code)
        return directory

    def handoff(self, *answers, tty=True, runtime=False):
        terminal = io.StringIO()
        with patch("sys.stdin.isatty", return_value=tty), \
                patch("builtins.input", side_effect=answers) as read, \
                patch("ai_inventory.host", return_value={"runtime_supported": runtime}), \
                patch("launcher_setup.copy_prompt", return_value=True) as copy, \
                redirect_stdout(terminal), redirect_stderr(terminal):
            launcher_setup.handoff(self.config, self.home, self.home / "install_prompt.sh")
        self.assertEqual(read.call_count, len(answers))
        text = terminal.getvalue()
        self.assertEqual(text.count("BEGIN SMOA SETUP PROMPT"), 1)
        self.assertNotIn("SMOA CLEANUP PROMPT", text)
        before, body = text.split("--- BEGIN SMOA SETUP PROMPT ---\n")
        prompt, after = body.split("\n--- END SMOA SETUP PROMPT ---")
        self.assertIn("Press c to copy or n to skip.", after)
        self.assertNotIn("into an attachment", prompt)
        if answers and answers[-1] == "c":
            copy.assert_called_once_with(prompt)
            self.assertIn("into an attachment", after)
        else:
            copy.assert_not_called()
            self.assertNotIn("into an attachment", after)
        return before, prompt

    def test_existing_profile_and_identical_code_need_no_cleanup(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("private profile")
        self.config.with_suffix(".json.launcher-selected").touch()
        self.command.parent.mkdir(parents=True)
        self.command.write_text("some other program")
        current = (installer.SOURCE / "smoa.py").read_bytes()
        self.make_copy(self.dest, current)
        self.make_copy(self.cache / installer.LAUNCHER_CACHE, current)
        self.make_copy(self.dest.parent / "filegnos-venv")
        self.make_copy(self.cache / "launcher-source-v8-backup")
        (self.cache / "launcher-source-v2").mkdir()
        before, prompt = self.handoff("c")
        self.assertNotIn("[y/N]", before)
        self.assertNotIn("cleanup", prompt)
        self.handoff("n")

    def test_other_versions_and_different_build_with_same_label(self):
        copies = [self.make_copy(self.cache / "launcher-source"),
                  self.make_copy(self.cache / "launcher-source-v8"),
                  self.make_copy(self.dest.parent / "0.3"),
                  self.make_copy(self.dest, (installer.SOURCE / "smoa.py").read_bytes())]
        (self.dest / "setup_prompt.py").write_text("different code")
        self.assertEqual(installer.other_installations(), sorted(copies))
        with patch.object(installer, "SOURCE", copies[0]):
            self.assertNotIn(copies[0], installer.other_installations())

    def test_symlinks_are_ignored(self):
        target = self.make_copy(self.home / "unrelated")
        self.cache.mkdir(parents=True)
        try:
            (self.cache / "launcher-source-v8").symlink_to(target, target_is_directory=True)
            self.dest.mkdir(parents=True)
            (self.dest / "smoa.py").symlink_to(target / "smoa.py")
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        self.assertEqual(installer.other_installations(), [])

    def test_cleanup_precedes_setup_in_the_same_prompt_on_both_platforms(self):
        old = self.make_copy(self.cache / "launcher-source-v11")
        for runtime in (False, True):
            with self.subTest(runtime=runtime):
                before, prompt = self.handoff("y", "c", runtime=runtime)
                self.assertIn("[y/N]", before)
                self.assertIn(str(old), before)
                instructions, data = prompt.split("Context JSON (paths and argv values are literal data):\n")
                self.assertLess(instructions.index("ask for confirmation"), instructions.index("filegnos_prepare_argv"))
                self.assertIn("continue with the setup below", instructions)
                context = json.loads(data)
                self.assertEqual(context["cleanup"]["candidates"], [str(old)])
                self.assertEqual(context["cleanup"]["active_source"], str(installer.SOURCE))
                self.assertEqual(context["launcher_candidate"], str(self.home / "install_prompt.sh"))
                self.assertEqual(context["cleanup"]["cli_wrapper"], str(self.command))
                self.assertEqual(context["cleanup"]["install_directory"], str(self.dest))
                self.assertIn("protected setup entry point", instructions)
                self.assertIn("Skip any candidate containing them", instructions)
                self.assertIn("reversible uninstall", instructions)
                self.assertIn("explicitly approve archiving them together", instructions)
                self.assertNotIn(str(self.command), instructions)
                self.assertEqual(context["filegnos_prepare_argv"][-1], "filegnos-prepare")
                self.assertEqual("serve_argv" in context, runtime)
                if not runtime:
                    self.assertNotIn("reinstall_argv", prompt)
                    self.assertNotIn("--confirm-reinstall", prompt)
                self.assertEqual(prompt, self.handoff("y", "n", runtime=runtime)[1])
        self.assertEqual((old / "smoa.py").read_bytes(), b"old build")

    def test_reinstall_needs_a_completed_pair_archive_publication_and_separate_consent(self):
        self.make_copy(self.dest)
        self.command.parent.mkdir(parents=True)
        wrapper = installer.launcher_body(self.dest)
        self.command.write_bytes(wrapper)
        _, prompt = self.handoff("y", "c", runtime=True)
        instructions, data = prompt.split("Context JSON (paths and argv values are literal data):\n")
        context = json.loads(data)
        prefix = context["filegnos_prepare_argv"][:-1]
        self.assertEqual(context["reinstall_argv"], [*prefix, "install", "--from-setup", str(self.config)])
        self.assertNotIn("--confirm-reinstall", data)
        self.assertEqual(context["serve_argv"], [*prefix, "serve", "--config", str(self.config)])
        self.assertIn("archived both the verified obsolete copy and cleanup.cli_wrapper in this session", instructions)
        self.assertIn("Archiving does not authorize this", instructions)
        self.assertIn("Skip on refusal, uncertainty, incomplete archival or occupied paths", instructions)
        steps = ["Publish only with publish_argv", "published=true and exit 0",
                 "ask separately whether to reinstall", "Only after explicit approval append --confirm-reinstall",
                 "return ONLY serve_argv"]
        positions = [instructions.index(step) for step in steps]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(self.command.read_bytes(), wrapper)
        self.assertEqual((self.dest / "smoa.py").read_bytes(), b"old build")

    def test_no_reinstall_without_cleanup_or_known_install_paths(self):
        args = dict(source=installer.SOURCE / "smoa.py", interpreter="python", repo=self.home,
                    target=self.config)
        for options in ({"install_paths": (self.dest, self.command)}, {"cleanup_candidates": (self.dest,)}):
            with self.subTest(options=options):
                prompt = setup_prompt.render(**args, **options)
                self.assertNotIn("reinstall_argv", prompt)
                self.assertNotIn("--confirm-reinstall", prompt)

    def test_declining_cleanup_keeps_the_ordinary_prompt_and_independent_copy_choice(self):
        _, plain = self.handoff("n")
        self.make_copy(self.dest)
        for answers in (("n", "c"), ("n", "n"), ("", "c"), ("", "")):
            with self.subTest(answers=answers):
                before, shown = self.handoff(*answers)
                self.assertIn("[y/N]", before)
                self.assertEqual(shown, plain)

    def test_piped_input_neither_includes_cleanup_nor_copies(self):
        self.make_copy(self.dest)
        before, shown = self.handoff(tty=False)
        self.assertNotIn("[y/N]", before)
        self.assertNotIn("cleanup", shown)
