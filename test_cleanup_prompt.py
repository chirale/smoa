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

    def handoff(self, answer, *, tty=True):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin.isatty", return_value=tty), \
                patch("builtins.input", return_value=answer) as read, \
                patch("launcher_setup.copy_prompt", return_value=True) as copy, \
                redirect_stdout(out), redirect_stderr(err):
            launcher_setup.handoff(self.config, self.home, self.home / "install_prompt.sh")
        self.assertEqual(read.call_count, int(tty and bool(err.getvalue())))
        prompts = [call.args[0] for call in copy.call_args_list]
        self.assertIn(prompts[0], out.getvalue())
        self.assertNotIn("CLEANUP PROMPT", out.getvalue())
        return err.getvalue(), prompts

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
        errors, prompts = self.handoff("c")
        self.assertEqual(errors, "")
        self.assertEqual(len(prompts), 1)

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

    def test_copy_only_the_displayed_cleanup_prompt_after_c(self):
        old = self.make_copy(self.cache / "launcher-source-v8")
        errors, prompts = self.handoff("c")
        self.assertEqual(len(prompts), 2)
        shown = errors.split("--- BEGIN SMOA CLEANUP PROMPT ---\n")[1].split(
            "\n--- END SMOA CLEANUP PROMPT ---")[0]
        self.assertEqual(prompts[1], shown)
        self.assertIn("replace the setup prompt", errors)
        self.assertIn("ask for confirmation", shown)
        self.assertIn("Filegnos", shown)
        self.assertEqual(json.loads(shown[shown.index("{"):])["candidates"], [str(old)])
        self.assertEqual((old / "smoa.py").read_bytes(), b"old build")

    def test_skip_and_piped_input_preserve_the_setup_prompt(self):
        self.make_copy(self.dest)
        for answer, tty in (("n", True), ("", True), ("c", False)):
            with self.subTest(answer=answer, tty=tty):
                errors, prompts = self.handoff(answer, tty=tty)
                self.assertIn("Press c to copy or n to skip.", errors)
                self.assertEqual(len(prompts), 1)
