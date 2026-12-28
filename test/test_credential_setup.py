"""A rejected Unsloth default must not block other services or save a secret."""
from argparse import Namespace
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import credential_setup


class CredentialSetupTest(unittest.TestCase):
    def test_rejected_default_does_not_block_omlx_or_persist_response_text(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        config = home / "mac.json"
        config.write_text(json.dumps({"profiles": {"D": {"engine": "dwarfstar", "port": 8118}}}))
        before = config.read_bytes()
        errors = io.StringIO()
        errors.isatty = lambda: True
        probes = [{"state": "rejected", "error": "private-response"}, {"state": "offline"}]
        with patch.dict(os.environ, {"HOME": str(home)}, clear=True), \
                patch("credential_setup.sys.platform", "darwin"), \
                patch("credential_setup.sys.stdin.isatty", return_value=True), \
                patch("credential_setup.sys.stderr", errors), patch("builtins.input", return_value="1"), \
                patch("credential_setup.credential_store.read", return_value=None), \
                patch("credential_setup.credential_store.write", side_effect=AssertionError), \
                patch("credential_setup.credential_store.prompt", side_effect=AssertionError), \
                patch("credential_probe.probe", side_effect=probes):
            self.assertEqual(credential_setup.main(Namespace(config=config, repo=home)), 0)
        self.assertEqual(credential_setup.read_defaults(config), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified"),
            dict(engine="omlx", port=8000, default="omlx", state="unverified")])
        self.assertEqual(config.read_bytes(), before)
        self.assertNotIn("private-response", errors.getvalue() + config.with_suffix(".credentials.json").read_text())
