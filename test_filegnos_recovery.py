"""Use only disposable homes, private local sockets and a synthetic database."""
from contextlib import closing, redirect_stderr
from importlib.util import find_spec
import io
import os
from pathlib import Path
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import filegnos_recovery as recovery
import filegnos_setup as setup


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.venv = self.home / ".local/share/smoa/filegnos-venv"
        self.state = self.home / ".filegnos"
        self.sock = self.state / "run/index.sock"
        self.sock.parent.mkdir(parents=True)
        self.db = self.state / "index.sqlite"

    @unittest.skipUnless(find_spec("filegnos"), "Put the Filegnos checkout on PYTHONPATH")
    def test_confirmed_reinstall_starts_a_fresh_service_and_preserves_old_schema(self):
        import filegnos

        self.enterContext(patch.dict(os.environ, {
            "HOME": str(self.home),
            "PYTHONPATH": str(Path(filegnos.__file__).resolve().parents[1]),
        }))
        with closing(sqlite3.connect(self.db)) as old:
            old.execute("PRAGMA user_version=99")
            old.execute("CREATE TABLE old_index(path TEXT)")
        before = self.db.read_bytes()

        def stop(child):
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)

        start = setup._start

        def track(python):
            child = start(python)
            self.addCleanup(stop, child)
            return child

        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="REINSTALL"), \
                patch.object(setup, "_client", return_value=(Path(sys.executable), True)) as client, \
                patch.object(setup, "_start", side_effect=track) as spawn, redirect_stderr(io.StringIO()):
            result = setup.prepare(interactive=True)
        client.assert_called_once_with(fresh=True)
        spawn.assert_called_once()
        self.assertEqual(result["service"], "started")
        self.assertEqual(result["indexed_roots"], 0)
        self.assertEqual((Path(result["backup"]) / ".filegnos/index.sqlite").read_bytes(), before)
        with filegnos.Index(read_only=True) as reader:
            self.assertEqual(reader.status()["schema_version"], 1)
            self.assertEqual(reader.status()["roots"], [])

    def test_backup_keeps_relative_paths_and_leaves_other_data_in_place(self):
        self.venv.mkdir(parents=True)
        python = self.venv / "pyvenv.cfg"
        data = [self.state / ("index.sqlite" + suffix) for suffix in ("", "-wal", "-shm", "-journal")]
        self.assertEqual(set(recovery.paths(self.venv)),
                         {*data, self.venv, self.sock, self.sock.with_suffix(".sock.dgram")})
        for path in [*data, python]:
            path.write_text(path.name)
        untouched = [self.state / "custom.sqlite", self.sock.parent / "other.sock",
                     self.venv.parent / "other", self.home / "my-project"]
        for path in untouched:
            path.write_text("untouched")
        backup = recovery.archive(self.venv)
        self.assertEqual(backup.parent, self.home)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        for path in [*data, python]:
            self.assertFalse(path.exists())
            self.assertEqual((backup / path.relative_to(self.home)).read_text(), path.name)
        for path in untouched:
            self.assertEqual(path.read_text(), "untouched")

    def test_empty_or_foreign_paths_and_wrong_endpoint_types_are_refused(self):
        with self.assertRaises(RuntimeError):
            recovery.archive(self.venv)
        self.db.write_text("keep")
        with self.assertRaises(RuntimeError):
            recovery.archive(self.home / "another-venv")
        self.sock.write_text("not a socket")
        with self.assertRaises(RuntimeError):
            recovery.archive(self.venv)
        self.assertEqual(self.db.read_text(), "keep")
        self.assertEqual(self.sock.read_text(), "not a socket")

    def test_active_interpreter_and_working_directory_are_protected(self):
        self.venv.mkdir(parents=True)
        with patch.object(sys, "executable", str(self.venv / "bin/python")), self.assertRaises(RuntimeError):
            recovery.archive(self.venv)
        with patch.object(Path, "cwd", return_value=self.venv), self.assertRaises(RuntimeError):
            recovery.archive(self.venv)
        self.assertTrue(self.venv.is_dir())

    def test_refuses_aliases_and_wrong_owner(self):
        self.db.write_text("keep")
        with patch.object(os, "getuid", return_value=os.getuid() + 1), self.assertRaises(RuntimeError):
            recovery.archive(self.venv)
        os.link(self.db, self.state / "another")
        with self.assertRaisesRegex(RuntimeError, "hard-linked"):
            recovery.archive(self.venv)
        self.assertEqual(self.db.read_text(), "keep")

    def test_linked_parents_and_broken_symlinks_are_refused(self):
        self.db.write_text("keep")
        (self.home / ".local").symlink_to(self.home / "elsewhere")
        with self.assertRaisesRegex(RuntimeError, "linked"):
            recovery.archive(self.venv)
        self.sock.symlink_to(self.home / "missing")
        with self.assertRaisesRegex(RuntimeError, "linked"):
            recovery.archive(self.venv)
        self.assertEqual(self.db.read_text(), "keep")

    def test_only_stale_stream_and_datagram_endpoints_can_move(self):
        self.db.write_text("keep")
        for path, kind in ((self.sock, socket.SOCK_STREAM),
                           (self.sock.with_suffix(".sock.dgram"), socket.SOCK_DGRAM)):
            with self.subTest(path=path):
                with socket.socket(socket.AF_UNIX, kind) as server:
                    server.bind(str(path))
                    if kind == socket.SOCK_STREAM:
                        server.listen()
                    with self.assertRaisesRegex(RuntimeError, "active Filegnos"):
                        recovery.archive(self.venv)
                    self.assertTrue(path.is_socket())
                    self.assertEqual(self.db.read_text(), "keep")
        backup = recovery.archive(self.venv)
        for name in ("index.sock", "index.sock.dgram"):
            self.assertTrue((backup / ".filegnos/run" / name).is_socket())

    def test_busy_database_and_shared_memory_block_all_moves(self):
        self.db.write_text("keep")
        shm = self.state / "index.sqlite-shm"
        shm.touch()
        for path in (self.db, shm):
            with self.subTest(path=path), subprocess.Popen(
                    [sys.executable, "-B", "-c",
                     "import fcntl,sys; f=open(sys.argv[1],'rb'); fcntl.lockf(f,fcntl.LOCK_SH); "
                     "print('ready',flush=True); sys.stdin.read()", str(path)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
                try:
                    self.assertEqual(child.stdout.readline(), b"ready\n")
                    with self.assertRaisesRegex(RuntimeError, "readers and writers"):
                        recovery.archive(self.venv)
                    self.assertEqual(self.db.read_text(), "keep")
                    self.assertTrue(shm.exists())
                finally:
                    child.stdin.close()

    def test_failed_move_restores_the_original_pair(self):
        self.db.write_text("old")
        wal = self.state / "index.sqlite-wal"
        wal.write_text("wal")
        rename = Path.rename

        def fail_second(path, target):
            if path == wal:
                raise OSError("simulated failure")
            return rename(path, target)

        with patch.object(Path, "rename", fail_second), self.assertRaisesRegex(RuntimeError, "interrupted"):
            recovery.archive(self.venv)
        self.assertEqual(self.db.read_text(), "old")
        self.assertEqual(wal.read_text(), "wal")

    def test_failure_does_not_attach_old_wal_to_a_concurrent_database(self):
        self.db.write_text("old")
        wal = self.state / "index.sqlite-wal"
        wal.write_text("wal")
        self.venv.mkdir(parents=True)
        rename = Path.rename

        def conflict(path, target):
            if path == self.venv:
                self.db.write_text("new")
                raise OSError("simulated failure")
            return rename(path, target)

        with patch.object(Path, "rename", conflict), self.assertRaisesRegex(RuntimeError, "interrupted"):
            recovery.archive(self.venv)
        self.assertEqual(self.db.read_text(), "new")
        self.assertFalse(wal.exists())
        self.assertTrue(self.venv.is_dir())
        backup, = self.home.glob(".smoa-filegnos-backup-*")
        self.assertEqual((backup / ".filegnos/index.sqlite").read_text(), "old")
        self.assertEqual((backup / ".filegnos/index.sqlite-wal").read_text(), "wal")
