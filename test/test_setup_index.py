"""Check first-run consent and macOS path aliases against private checkpoints."""
from contextlib import redirect_stderr
from importlib.util import find_spec
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import setup_index
from test.fixtures.index_service import FilegnosService


@unittest.skipUnless(find_spec("filegnos"), "Put Filegnos on PYTHONPATH to test indexing")
class IndexingTests(FilegnosService, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.writer = self.serve()
        self.root = self.home / "AI"
        self.root.mkdir()

    def test_case_alias_cannot_reintroduce_an_excluded_subtree(self):
        private = self.root / "private"
        private.mkdir()
        self.writer.scan(self.root, exclude=[private])
        before = self.writer.status()["roots"]
        alternate = self.root / "Private"
        alternate.mkdir(exist_ok=True)
        # Exercise native lookup on case-insensitive volumes and emulate it elsewhere.
        if not alternate.samefile(private):
            self.enterContext(patch.object(Path, "samefile", return_value=True))
        with self.assertRaisesRegex(ValueError, "alternate spelling"):
            setup_index.update([alternate], interactive=False)
        self.assertEqual(self.writer.status()["roots"], before)
        self.assertIsNone(self.writer.get(alternate))

    def test_first_consent_then_reuse_and_refresh(self):
        messages = self.enterContext(redirect_stderr(io.StringIO()))
        binary = self.root / "ds4-server"
        binary.write_text("#!/bin/sh\nexit 99")
        binary.chmod(0o700)
        other = self.home / ".omlx/models"
        other.mkdir(parents=True)
        self.enterContext(patch("setup_index._known", return_value=[self.root, other]))
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        answer = self.enterContext(patch("builtins.input", return_value=""))
        self.assertEqual(setup_index.update(), [])
        self.assertEqual(self.writer.status()["roots"], [])
        self.assertIn(str(other), messages.getvalue())
        answer.return_value = "sì"
        self.assertCountEqual(setup_index.update(), [self.root, other])
        self.assertEqual(self.writer.get(binary)["semantic_status"], "pending")
        first = self.writer.status()["roots"]
        self.assertEqual(setup_index.update(), [])
        self.assertEqual(answer.call_count, 2)
        self.assertEqual(self.writer.status()["roots"], first)
        (other / "added").touch()
        # Ensure observable directory metadata changes on coarse filesystems.
        os.utime(other, (123456, 123456))
        self.assertEqual(setup_index.update(), [other])
        self.assertIsNotNone(self.writer.get(other / "added"))
