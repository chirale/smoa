"""Discovery consent using the real CLI and synthetic history only."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from test.fixtures.filegnos import fake_filegnos
from unittest.mock import patch

import discovery
import history_hints
import smoa


class DiscoveryConsentTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(fake_filegnos())
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.home / "project"
        (self.repo / ".git").mkdir(parents=True)
        self.enterContext(chdir(self.repo))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "PATH": ""}, clear=True))
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("Unexpected network access")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Unexpected process")))
        self.enterContext(patch.object(discovery, "binary", return_value=None))
        self.enterContext(patch("local_providers.config_files", return_value=[]))
        self.standard = self.home / ".zsh_history"
        self.standard.write_text("omlx serve --port 8844\n", encoding="utf-8")
        self.defaults = self.enterContext(
            patch.object(discovery, "default_history", wraps=discovery.default_history))
        self.collect = self.enterContext(
            patch.object(history_hints, "collect", wraps=history_hints.collect))

    def launch(self, *args, answer, tty=True):
        stream = io.StringIO(answer)
        stream.isatty = lambda: tty
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["smoa.py", "discover", *map(str, args)]), \
                patch("sys.stdin", stream), redirect_stdout(out), redirect_stderr(err):
            smoa.main()
        self.consumed = stream.tell()
        return out.getvalue()

    def report(self):
        self.assertTrue((self.repo / "mac.json").is_file())
        return json.loads((self.repo / "mac.discovery.json").read_text(encoding="utf-8"))

    def assert_no_history(self, report):
        self.defaults.assert_not_called()
        self.collect.assert_not_called()
        self.assertEqual(report["history_files"], 0)
        self.assertEqual(report["matches_by_service"], {})

    def test_choice_two_for_this_run_only(self):
        self.launch(answer="2\n")
        self.assertEqual(self.report()["matches_by_service"], {"omlx": 1})
        self.defaults.assert_called_once()
        self.collect.assert_called_once_with([self.standard], self.home)
        self.defaults.reset_mock()
        self.collect.reset_mock()
        inventory = self.launch("--inventory-only", answer="\n")
        self.assertGreater(self.consumed, 0)
        self.assert_no_history(json.loads(inventory))

    def test_nonterminal_does_not_read_piped_choice_two(self):
        self.launch(answer="2\n", tty=False)
        self.assertEqual(self.consumed, 0)
        self.assert_no_history(self.report())
