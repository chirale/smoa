"""Use only disposable homes, private local sockets and a synthetic database."""
from contextlib import closing, redirect_stderr
from importlib.util import find_spec
import io
import os
from pathlib import Path
import signal
import socket
import sqlite3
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

    def test_only_a_stale_endpoint_can_move(self):
        self.db.write_text("keep")
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(self.sock))
            server.listen()
            with self.assertRaisesRegex(RuntimeError, "active Filegnos"):
                recovery.archive(self.venv)
            self.assertTrue(self.sock.is_socket())
            self.assertEqual(self.db.read_text(), "keep")

        backup = recovery.archive(self.venv)
        self.assertTrue((backup / ".filegnos/run/index.sock").is_socket())
        self.assertEqual((backup / ".filegnos/index.sqlite").read_text(), "keep")
