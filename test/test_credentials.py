"""Synthetic OpenCode credentials; no real configs, services or keys."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import calibration
import calibration_exchange
import credential_store
import discovery
import smoa


class CredentialRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("credential_store.read", return_value=None))
        self.enterContext(patch("pathlib.Path.home", return_value=self.root))
        self.file = self.root / ".config/opencode/opencode.json"
        self.file.parent.mkdir(parents=True)
        self.profile = dict(engine="omlx", backend="metal", model="coder", port=8123,
                            start=["unused-engine"], opencode_model="omlx/coder", key_env="OMLX_API_KEY")
        self.cfg = dict(cycles=1, profiles={"one": self.profile},
                        sequence={phase: "one" for phase in ("I1", "P1", "M1")},
                        checks=[["unused-check"]], repository=str(self.root))
        self.write_key("synthetic-private-value")

    def write_key(self, value):
        self.file.write_text(json.dumps({"provider": {"omlx": {
            "options": {"baseURL": "http://127.0.0.1:8123/v1", "apiKey": value},
            "models": {"coder": {}}}}}))

    def test_existing_profile_reuses_key_without_export_or_saved_secret(self):
        before = calibration.identity(self.cfg)
        smoa.validate_run(self.cfg, "run")
        self.assertIn("opencode_auth", self.profile)
        self.assertEqual(smoa.profile_key(self.profile), "synthetic-private-value")
        self.assertNotIn("OMLX_API_KEY", os.environ)
        self.assertNotIn("synthetic-private-value", json.dumps(self.cfg))
        self.assertEqual(before, calibration.identity(self.cfg))
        self.assertEqual(calibration_exchange._options(self.profile), {})
        self.write_key("rotated-private-value")
        self.assertEqual(smoa.profile_key(self.profile), "rotated-private-value")

    def test_keychain_reference_reaches_engine_and_client_without_exports(self):
        self.write_key("{env:ACTUAL_PROVIDER_KEY}")
        secret = "keychain-synthetic-value"
        with patch.object(credential_store, "read", side_effect=lambda name: secret if name == "ACTUAL_PROVIDER_KEY" else None):
            smoa.validate_run(self.cfg, "run")
            self.assertEqual(smoa.profile_key(self.profile), secret)
            self.assertNotIn("credential_unavailable", discovery.configuration_issues(self.cfg))
            server = Mock()
            server.poll.return_value = None
            with patch("smoa.job", return_value=(0, "response")) as job, \
                    patch("smoa.opencode_client.parse", return_value="parsed"):
                result = smoa.agent_result(self.cfg, self.root, self.profile, "I1", "task",
                                          self.root / "client.log", server, 10, Mock(), False)
            self.assertEqual(result, "parsed")
            self.assertEqual(job.call_args.kwargs["env"]["ACTUAL_PROVIDER_KEY"], secret)
            self.assertEqual(job.call_args.kwargs["env"]["OMLX_API_KEY"], secret)
            with patch("smoa.sp.Popen") as launch, patch("smoa.activate"), \
                    patch("smoa.stop"), patch("smoa.assert_idle"):
                with smoa.service(self.cfg, "one", "test", self.root, Mock(), "demo"):
                    pass
            self.assertEqual(launch.call_args.kwargs["env"]["OMLX_API_KEY"], secret)
        self.assertNotIn("ACTUAL_PROVIDER_KEY", os.environ)
        self.assertNotIn(secret, json.dumps(self.cfg))
