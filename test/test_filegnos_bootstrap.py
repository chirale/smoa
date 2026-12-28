"""Preparation tests never install packages or contact a user's Filegnos service."""
from importlib.util import find_spec
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import filegnos_setup as setup


@unittest.skipUnless(find_spec("filegnos"), "Install Filegnos to run the real bootstrap test")
class FilegnosBootstrapIntegrationTest(unittest.TestCase):
    def test_start_and_reuse_without_rescanning_or_enriching(self):
        import filegnos

        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(home),
            "PYTHONPATH": str(Path(filegnos.__file__).resolve().parents[1]),
        }))
        self.assertEqual(Path.home(), home)
        # Fail before any installation attempt if the child cannot import the client.
        self.enterContext(patch.object(setup, "managed_python", side_effect=AssertionError))
        root = home / "Models"
        root.mkdir()
        (root / "pending.gguf").write_bytes(b"fixture")
        with filegnos.Index() as writer:
            writer.scan(root)
            before = writer.status()
        (root / "later.gguf").write_bytes(b"new")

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

        with patch.object(setup, "_start", side_effect=track) as spawn:
            first = setup.prepare()
            self.assertEqual(first, {"python": sys.executable, "installed": False,
                                     "service": "started", "indexed_roots": 1})
            self.assertEqual(setup.prepare(), {**first, "service": "reused"})
        spawn.assert_called_once()
        with filegnos.Index(read_only=True) as reader:
            self.assertEqual(reader.status(), before)
