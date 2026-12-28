"""Exercise the real uninstall launcher against a disposable per-user install."""
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer


SCRIPT = Path(__file__).resolve().parents[1] / "uninstall.sh"


class UninstallTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root / "test user's home"
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home),
            "PATH": str(Path(sys.executable).parent) + os.pathsep + os.defpath,
            "PYTHONDONTWRITEBYTECODE": "1",
        }, clear=True))
        self.addCleanup(os.umask, os.umask(0o077))
        self.dest, self.command = installer.locations()
        self.assertTrue(all(path.is_relative_to(self.home) for path in (self.dest, self.command)))
        self.backups = self.dest.parent / "backups"
        installer.install_program(self.dest, self.command)
        self.wrapper = self.command.read_bytes()

    def launch(self, *args, answer="y\n", tty=True):
        argv = ["sh", SCRIPT, *args]
        if not tty:
            return subprocess.run(argv, cwd=self.home, input=answer, text=True,
                                  capture_output=True, timeout=10)
        master, slave = pty.openpty()
        try:
            os.write(master, answer.encode())
            return subprocess.run(argv, cwd=self.home, stdin=slave, stdout=slave,
                                  stderr=subprocess.PIPE, text=True, timeout=10)
        finally:
            os.close(slave)
            os.close(master)

    def snapshot(self):
        entries = {}
        for path in self.home.rglob("*"):
            info = path.lstat()
            entries[path.relative_to(self.home)] = (info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns)
        return entries

    def legacy_tree(self, version):
        program = self.dest.with_name(version)
        if program != self.dest:
            shutil.copytree(self.dest, program)
        (program / ".smoa-install.json").unlink()
        with (program / "installer.py").open("a") as module:
            module.write(f'\nVERSION = "{version}"\n')
        return program

    def archive_selected(self, *args):
        previous = set(self.backups.glob("*"))
        result = self.launch(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        backup, = set(self.backups.glob("*")) - previous
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        return backup

    def archive(self):
        backup = self.archive_selected()
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.command.exists())
        self.assertEqual((backup / self.command.name).read_bytes(), self.wrapper)
        self.assertTrue((backup / self.dest.name / ".smoa-install.json").is_file())
        return backup

    def test_absent_cli_lists_remaining_paths_without_writing_or_prompting(self):
        old = self.legacy_tree("0.3")
        cache = self.home / ".cache/smoa/launcher-source-v11"
        shutil.copytree(old, cache)
        config = self.home / ".config/smoa"
        for path in (config / "mac.json", self.home / ".filegnos/index.sqlite",
                     self.dest.parent / "filegnos-venv/pyvenv.cfg"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("untouched")
        self.archive()
        original = self.snapshot()
        for args in (("--dry-run",), ()):
            with self.subTest(args=args):
                result = self.launch(*args, tty=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                for path in (cache, old, config, self.backups):
                    self.assertIn(str(path.relative_to(self.home)), result.stdout)
                self.assertEqual(self.snapshot(), original)

    def test_program_without_command_round_trips_with_and_without_manifest(self):
        self.command.unlink()
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    self.legacy_tree(self.dest.name)
                module = self.dest / "installer.py"
                before = module.read_bytes()
                backup = self.archive_selected()
                self.assertFalse(self.dest.exists())
                self.assertFalse((backup / self.command.name).exists())
                self.assertFalse(self.command.exists())
                result = self.launch("--restore", backup)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(module.read_bytes(), before)
                self.assertEqual((self.dest / ".smoa-install.json").exists(), not legacy)
                self.assertFalse(self.command.exists())

    def test_orphan_wrapper_round_trips_even_without_the_program_parent(self):
        self.dest.rename(self.home / "detached")
        self.dest.parent.rmdir()
        original = self.snapshot()
        preview = self.launch("--dry-run", tty=False)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(str(self.command.relative_to(self.home)), preview.stdout)
        self.assertEqual(self.snapshot(), original)
        backup = self.archive_selected()
        self.assertFalse(self.command.exists())
        self.assertEqual((backup / self.command.name).read_bytes(), self.wrapper)
        self.assertFalse((backup / self.dest.name).exists())
        result = self.launch("--restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.command.read_bytes(), self.wrapper)
        self.assertTrue(os.access(self.command, os.X_OK))
        self.assertFalse(self.dest.exists())

    def test_selecting_a_legacy_version_leaves_the_current_pair_in_place(self):
        old = self.legacy_tree("0.3")
        module = old / "installer.py"
        before = module.read_bytes()
        active = self.dest.stat().st_ino, self.command.stat().st_ino
        backup = self.archive_selected("--version", "0.3")
        self.assertFalse(old.exists())
        self.assertFalse((backup / self.command.name).exists())
        self.assertEqual(installer.inspect_installation().status, "current")
        self.assertEqual((self.dest.stat().st_ino, self.command.stat().st_ino), active)
        result = self.launch("--restore", backup)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(module.read_bytes(), before)
        self.assertEqual(installer.inspect_installation().status, "current")
        self.assertEqual((self.dest.stat().st_ino, self.command.stat().st_ino), active)

    def test_round_trip_preserves_local_edits_and_unrelated_data(self):
        protected = [self.home / name for name in (
            ".config/smoa/mac.json", ".config/smoa/mac.discovery.json", ".config/smoa/mac.json.bck",
            ".config/smoa/mac.credentials.json", ".filegnos/index.sqlite",
            ".local/share/smoa/filegnos-venv/pyvenv.cfg", ".cache/smoa/launcher-source-v1/smoa.py",
            "models/local.gguf")]
        for path in protected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(path.name)
        (self.dest / "README.md").write_bytes(b"local edit")
        backup = self.archive()
        self.assertTrue(installer.pending_reinstall())
        self.assertEqual((backup / self.dest.name / "README.md").read_bytes(), b"local edit")
        for path in protected:
            self.assertEqual(path.read_text(), path.name)
        archived = self.snapshot()
        preview = self.launch("--restore", "--dry-run", tty=False)
        self.assertEqual(preview.returncode, 0, preview.stdout)
        self.assertIn(backup.name, preview.stdout)
        self.launch()
        self.launch("--restore", answer="\n")
        self.launch("--restore", tty=False)
        self.assertEqual(self.snapshot(), archived)
        result = self.launch("--restore", backup)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(installer.pending_reinstall())
        self.assertEqual(self.command.read_bytes(), self.wrapper)
        self.assertTrue(os.access(self.command, os.X_OK))
        self.assertEqual((self.dest / "README.md").read_bytes(), b"local edit")
        for path in protected:
            self.assertEqual(path.read_text(), path.name)

    def test_default_restore_selects_the_latest_backup(self):
        first = self.archive()
        installer.install_program(self.dest, self.command)
        (self.dest / "README.md").write_bytes(b"second install")
        self.archive()
        result = self.launch("--restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dest / "README.md").read_bytes(), b"second install")
        self.assertEqual((first / self.command.name).read_bytes(), self.wrapper)
