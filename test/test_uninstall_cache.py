"""Use an offline Git fixture to check selective launcher cache recovery."""
from contextlib import chdir, redirect_stdout
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer
import install_state
import uninstall


@unittest.skipUnless(shutil.which("git"), "The standalone launcher requires Git")
class CacheRemovalTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "PATH": os.environ["PATH"],
                                                 "GIT_CONFIG_NOSYSTEM": "1"}, clear=True))
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.cache = self.home / ".cache/smoa/launcher-source-v13"
        self.cache.mkdir(parents=True)
        for name in ("smoa.py", "installer.py", "discovery.py", "LICENSE"):
            (self.cache / name).write_text("SMoA fixture")
        (self.cache / ".gitignore").write_text("private*\n")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "Fixture")
        self.git("remote", "add", "origin", "https://github.com/chirale/smoa.git")
        self.git("update-ref", "refs/remotes/origin/HEAD", "HEAD")
        self.args = ("--cache", self.cache.name)
        self.backups = self.home / ".local/share/smoa/backups"

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.cache), *args], check=True, capture_output=True)

    def invoke(self, *args, consent=True):
        with patch.object(sys, "argv", ["uninstall.sh", *map(str, args)]), \
                patch("uninstall._confirm", return_value=consent) as confirm:
            uninstall.main()
        return confirm

    def test_cache_alone_preview_archive_and_restore(self):
        self.invoke(*self.args, "--dry-run").assert_not_called()
        self.invoke(*self.args, consent=False)
        self.assertFalse(self.backups.parent.exists())
        with chdir(self.cache), self.assertRaises(ValueError):
            self.invoke(*self.args)
        self.invoke(*self.args)
        self.assertFalse(self.cache.exists())
        self.assertFalse(installer.pending_reinstall())
        self.invoke("--restore", "--dry-run").assert_not_called()
        self.invoke("--restore")
        self.assertEqual((self.cache / "smoa.py").read_text(), "SMoA fixture")
        self.assertFalse(installer.pending_reinstall())

    def test_cache_backup_never_masks_pending_cli_reinstallation(self):
        installer.install_program(*installer.locations())
        self.invoke()
        self.invoke(*self.args)
        self.assertTrue(installer.pending_reinstall())
        self.invoke("--restore")
        self.assertTrue(installer.pending_reinstall())
        self.invoke("--restore")
        self.assertEqual(installer.inspect_installation().status, "current")

    def test_unknown_changed_ignored_staged_or_redirected_cache_is_never_moved(self):
        for name in ("../launcher-source-v13", str(self.cache), "filegnos-venv", "launcher-source-v1-user"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.invoke("--cache", name)
        for name in ("notes", "private.txt"):
            file = self.cache / name
            file.write_text("keep")
            with self.assertRaises(ValueError):
                self.invoke(*self.args)
            file.unlink()
        (self.cache / "smoa.py").write_text("edited")
        with self.assertRaises(ValueError):
            self.invoke(*self.args)
        self.git("add", "smoa.py")
        (self.cache / "smoa.py").write_text("SMoA fixture")
        with self.assertRaises(ValueError):
            self.invoke(*self.args)
        other = self.cache.rename(self.home / "elsewhere")
        self.cache.symlink_to(other)
        with self.assertRaises(ValueError):
            self.invoke(*self.args)
        self.assertFalse(self.backups.exists())

    def test_restore_refuses_occupied_path_and_modified_backup(self):
        self.invoke(*self.args)
        backup = install_state.backup_path()
        self.cache.mkdir()
        with self.assertRaises(ValueError):
            self.invoke("--restore", backup)
        self.cache.rmdir()
        (backup / "cache/smoa.py").write_text("edited")
        with self.assertRaises(ValueError):
            self.invoke("--restore", backup)
        self.assertFalse(self.cache.exists())

    def test_refuse_redirected_git_metadata(self):
        head = self.cache / ".git/HEAD"
        head.symlink_to(head.rename(self.home / "outside"))
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            self.invoke(*self.args)
        self.assertFalse(self.backups.exists())
