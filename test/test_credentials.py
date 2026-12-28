"""Synthetic OpenCode credentials; no real configs, services or keys."""
import json
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import calibration
import calibration_exchange
import credential_store
import discovery
import local_providers
import smoa
from test import test_discovery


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

    def test_http_and_service_receive_key_only_in_memory(self):
        smoa.validate_run(self.cfg, "run")
        connection = Mock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = b'{}'
        with patch("smoa.http.client.HTTPConnection", return_value=connection):
            self.assertEqual(smoa.api(self.profile, "/v1/models", 1), {})
        self.assertEqual(connection.request.call_args.kwargs["headers"]["Authorization"],
                         "Bearer synthetic-private-value")
        with patch("smoa.sp.Popen") as launch, patch("smoa.activate"), \
                patch("smoa.stop"), patch("smoa.assert_idle"):
            with smoa.service(self.cfg, "one", "test", self.root, Mock(), "demo"):
                pass
        self.assertEqual(launch.call_args.kwargs["env"]["OMLX_API_KEY"], "synthetic-private-value")
        self.assertNotIn("OMLX_API_KEY", os.environ)
        self.assertNotIn("synthetic-private-value", json.dumps(self.cfg))

    def test_mismatching_profile_cannot_use_another_route_key(self):
        smoa.validate_run(self.cfg, "run")
        self.profile["port"] = 8999
        with self.assertRaisesRegex(ValueError, "does not match"):
            smoa.profile_key(self.profile)

    def test_explicit_environment_remains_supported(self):
        os.environ["OMLX_API_KEY"] = "environment-value"
        smoa.validate_run(self.cfg, "run")
        self.assertNotIn("opencode_auth", self.profile)
        self.assertEqual(smoa.profile_key(self.profile), "environment-value")

    def test_unsloth_default_env_also_reuses_opencode(self):
        model = self.root / "model.gguf"
        model.touch()
        self.profile.update(engine="unsloth", key_env="UNSLOTH_API_KEY",
                            studio_model_path=str(model), opencode_model="unsloth/coder")
        source = json.loads(self.file.read_text())
        source["provider"]["unsloth"] = source["provider"].pop("omlx")
        self.file.write_text(json.dumps(source))
        smoa.validate_run(self.cfg, "run")
        self.assertEqual(smoa.profile_key(self.profile), "synthetic-private-value")
        self.assertNotIn("UNSLOTH_API_KEY", os.environ)

    def test_missing_referenced_env_does_not_request_template_env(self):
        self.write_key("{env:ACTUAL_PROVIDER_KEY}")
        with self.assertRaises(ValueError) as error:
            smoa.validate_run(self.cfg, "run")
        self.assertNotIn("OMLX_API_KEY", str(error.exception))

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

    def test_documented_default_does_not_become_a_server_password(self):
        self.write_key("{env:OMLX_API_KEY}")
        self.profile["auth_default"] = "omlx"
        self.profile["opencode_auth"] = local_providers.credential_reference(
            [self.file], dict(provider="omlx", model="coder", port=8123))
        with patch.dict(os.environ, {"OMLX_API_KEY": "old-environment-key"}), \
                patch.object(credential_store, "read", side_effect=AssertionError("No Keychain needed")):
            smoa.validate_run(self.cfg, "run")
            self.assertEqual(smoa.profile_key(self.profile), "omlx")
            self.assertEqual(local_providers.credential_environment(
                self.profile["opencode_auth"], default="omlx"), {"OMLX_API_KEY": "omlx"})
            with patch("smoa.sp.Popen") as launch, patch("smoa.activate"), \
                    patch("smoa.stop"), patch("smoa.assert_idle"):
                with smoa.service(self.cfg, "one", "test", self.root, Mock(), "demo"):
                    pass
            self.assertNotIn("OMLX_API_KEY", launch.call_args.kwargs["env"])
            self.assertEqual(os.environ["OMLX_API_KEY"], "old-environment-key")

    def test_arbitrary_literal_is_not_an_allowed_public_default(self):
        self.profile["auth_default"] = "not-a-documented-default"
        with self.assertRaisesRegex(ValueError, "documented"):
            smoa.profile_key(self.profile)
        self.assertIn("credential_unavailable", discovery.configuration_issues(self.cfg))

    def test_public_default_still_requires_matching_route_and_provider_value(self):
        self.write_key("{env:OMLX_API_KEY}")
        self.profile["auth_default"] = "omlx"
        self.profile["opencode_auth"] = local_providers.credential_reference(
            [self.file], dict(provider="omlx", model="coder", port=8123))
        self.profile["port"] = 8999
        with self.assertRaisesRegex(ValueError, "does not match"):
            smoa.profile_key(self.profile)
        self.profile["port"] = 8123
        for value in ("different-secret", "prefix-{env:OMLX_API_KEY}"):
            self.write_key(value)
            with self.assertRaisesRegex(ValueError, "does not match") as error:
                smoa.profile_key(self.profile)
            self.assertNotIn("different-secret", str(error.exception))

    def test_compound_provider_expression_is_not_expanded_twice_for_client(self):
        self.write_key("prefix-{env:OMLX_API_KEY}")
        with patch.object(credential_store, "read", return_value="component"):
            smoa.validate_run(self.cfg, "run")
            server = Mock()
            server.poll.return_value = None
            with patch("smoa.job", return_value=(0, "response")) as job, \
                    patch("smoa.opencode_client.parse", return_value="parsed"):
                smoa.agent_result(self.cfg, self.root, self.profile, "I1", "task",
                                  self.root / "client.log", server, 10, Mock(), False)
            self.assertEqual(job.call_args.kwargs["env"]["OMLX_API_KEY"], "component")
            self.assertEqual(smoa.profile_key(self.profile), "prefix-component")


class CredentialDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def default_template(self, port=8123):
        f = self.fixture
        f.providers["omlx"]["settings"]["apiKey"] = "{env:OMLX_API_KEY}"
        f.update_config()
        template = f.home / "template.json"
        template.write_text(json.dumps({"profiles": {"X_I2M": {
            "engine": "omlx", "port": port, "opencode_model": "omlx/Inkling-2-Mini-8bit",
            "auth_default": "omlx"}}, "sequence": {}, "fallbacks": {}}))
        return template

    def test_selected_default_survives_discovery_without_keychain_or_secret(self):
        f = self.fixture
        template = self.default_template()
        with patch.object(credential_store, "read", side_effect=AssertionError("Public default needs no key")):
            f.launch("--config", template, "--route", "X_I2M=omlx/Inkling-2-Mini-8bit")
        cfg = json.loads(f.cfg.read_text())
        report = json.loads(f.report.read_text())
        self.assertEqual(cfg["profiles"]["X_I2M"]["auth_default"], "omlx")
        self.assertEqual(report["env_missing"], [])
        self.assertEqual(report["auth_missing"], {})
        self.assertTrue(report["configured"])

    def test_default_is_not_reused_when_discovery_changes_the_port(self):
        f = self.fixture
        template = self.default_template(port=8999)
        with patch.object(credential_store, "read", return_value=None):
            f.launch("--config", template, "--route", "X_I2M=omlx/Inkling-2-Mini-8bit")
        cfg = json.loads(f.cfg.read_text())
        report = json.loads(f.report.read_text())
        self.assertNotIn("auth_default", cfg["profiles"]["X_I2M"])
        self.assertIn("X_I2M", report["auth_missing"])
        self.assertFalse(report["configured"])

    def test_discovery_stores_references_and_no_secrets(self):
        f = self.fixture
        f.launch()
        cfg = json.loads(f.cfg.read_text())
        report = json.loads(f.report.read_text())
        self.assertEqual(report["required_env"], [])
        self.assertEqual(report["env_missing"], [])
        self.assertEqual(report["auth_missing"], {})
        self.assertIn("opencode_auth", cfg["profiles"]["U_MG15"])
        self.assertIn("opencode_auth", cfg["profiles"]["X_I2M"])
        self.assertNotIn("local-secret", f.cfg.read_text() + f.report.read_text())

    def test_missing_opencode_env_is_reported_without_requesting_default_names(self):
        f = self.fixture
        f.providers["omlx"]["settings"]["apiKey"] = "{env:ACTUAL_PROVIDER_KEY}"
        f.update_config()
        f.launch()
        report = json.loads(f.report.read_text())
        self.assertEqual(report["env_missing"], [])
        self.assertIn("X_I2M", report["auth_missing"])
        self.assertFalse(report["configured"])

    def test_interactive_discovery_resolves_ambiguous_weights(self):
        f = self.fixture
        f.create_gguf("Studio models/Muse-Glimmer-1.5-Q8.gguf")
        f.providers["unsloth"]["models"] = {"Muse-Glimmer-1.5": {}}
        f.update_config()
        with patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", return_value="2") as ask, patch("sys.stderr", io.StringIO()):
            f.launch("--models", f.home / "Studio models")
        ask.assert_called_once()
        cfg = json.loads(f.cfg.read_text())
        self.assertTrue(cfg["profiles"]["U_MG15"]["studio_model_path"].endswith("Q8.gguf"))
        self.assertTrue(json.loads(f.report.read_text())["configured"])

    def test_inventory_only_does_not_prompt_for_ambiguous_weights(self):
        f = self.fixture
        f.create_gguf("Studio models/Muse-Glimmer-1.5-Q8.gguf")
        f.providers["unsloth"]["models"] = {"Muse-Glimmer-1.5": {}}
        f.update_config()
        with patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", side_effect=AssertionError("Unexpected menu")):
            report = json.loads(f.launch("--inventory-only", "--models", f.home / "Studio models"))
        self.assertFalse(report["configured"])


if __name__ == "__main__":
    unittest.main()
