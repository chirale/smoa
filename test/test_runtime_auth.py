"""Selected-service authentication and private reference updates, without live APIs."""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

import runtime_auth


class RuntimeAuthTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = self.root / "mac.json"
        self.profile = {"engine": "unsloth", "port": 8888, "key_env": "UNSLOTH_API_KEY",
                        "opencode_model": "unsloth/model"}
        self.store = {}
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("credential_store.sys.platform", "darwin"))
        self.enterContext(patch("credential_store.read", side_effect=self.store.get))
        self.prompt = self.enterContext(patch("credential_store.prompt", side_effect=self.save_key))
        self.probe = self.enterContext(patch("credential_probe.probe", return_value={"state": "verified"}))
        self.enterContext(patch("builtins.input", side_effect=AssertionError("Unexpected second question")))
        self.output = self.enterContext(patch("runtime_auth.sys.stderr", io.StringIO()))
        self.enterContext(patch.object(self.output, "isatty", return_value=True))

    def save_key(self, name):
        self.store[name] = "synthetic-private-key"
        return True

    def prepare(self, **kwargs):
        result = runtime_auth.prepare(self.profile, config=self.config, interactive=True, **kwargs)
        self.assertNotIn("synthetic-private-key", json.dumps(result))
        self.assertNotIn("synthetic-private-key", self.output.getvalue())
        return result

    def test_rejected_default_uses_available_personal_key_before_asking(self):
        self.profile["auth_default"] = "not-needed"
        self.store["UNSLOTH_API_KEY"] = "synthetic-private-key"
        self.probe.side_effect = [{"state": "rejected"}, {"state": "verified"}]
        result = self.prepare(active=True)
        self.assertNotIn("auth_default", result)
        self.assertEqual(result["key_env"], "UNSLOTH_API_KEY")
        self.assertEqual(self.probe.call_args_list, [
            call("unsloth", 8888, "not-needed"), call("unsloth", 8888, "synthetic-private-key")])
        self.prompt.assert_not_called()
        self.assertEqual(self.profile["auth_default"], "not-needed")

    def test_wrong_new_key_preserves_configuration_and_never_echoes_response(self):
        self.profile["auth_default"] = "not-needed"
        self.probe.return_value = {"state": "rejected", "error": "synthetic-private-key"}
        with self.assertRaisesRegex(ValueError, "did not verify") as error:
            self.prepare(active=True)
        self.assertNotIn("synthetic-private-key", str(error.exception) + self.output.getvalue())
        self.assertFalse(self.config.exists())


class RuntimeAuthPersistenceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.config = self.root / "mac.json"
        self.original = {"engine": "unsloth", "port": 8888, "auth_default": "not-needed",
                         "model": "model", "start": ["/bin/server"]}
        self.document = {"profiles": {"U": self.original, "other": {"engine": "omlx"}},
                         "repository": "/project", "checks": ["test"], "sequence": {}}
        self.raw = (json.dumps(self.document) + "\n").encode()
        self.config.write_bytes(self.raw)
        self.effective = dict(self.original, key_env="UNSLOTH_API_KEY")
        self.effective.pop("auth_default")

    def test_only_auth_references_change_and_numbered_private_backups_preserve_bytes(self):
        existing = self.config.with_name("mac.json.bck")
        existing.write_bytes(b"old backup")
        self.effective["model"] = "ignored-other-change"
        backup = runtime_auth.persist(self.config, "U", self.original, self.effective)
        self.assertEqual(backup.name, "mac.json.1.bck")
        self.assertEqual(backup.read_bytes(), self.raw)
        self.assertEqual(existing.read_bytes(), b"old backup")
        saved = json.loads(self.config.read_text())
        expected = copy.deepcopy(self.document)
        expected["profiles"]["U"].pop("auth_default")
        expected["profiles"]["U"]["key_env"] = "UNSLOTH_API_KEY"
        self.assertEqual(saved, expected)
        if os.name == "posix":
            self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertFalse(list(self.root.glob("*.tmp")))
