"""Selected-service authentication and private reference updates, without live APIs."""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

import credential_setup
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
        self.answer = self.enterContext(patch("builtins.input", return_value="2"))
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

    def test_existing_keychain_needs_no_question_or_probe_for_stopped_service(self):
        self.store["UNSLOTH_API_KEY"] = "synthetic-private-key"
        before = copy.deepcopy(self.profile)
        self.assertEqual(self.prepare(), before)
        self.assertEqual(self.profile, before)
        self.prompt.assert_not_called()
        self.answer.assert_not_called()
        self.probe.assert_not_called()

    def test_explicit_environment_credential_is_reused_without_global_mutation(self):
        with patch.dict(os.environ, {"UNSLOTH_API_KEY": "synthetic-private-key"}):
            before = dict(os.environ)
            self.prepare()
            self.assertEqual(dict(os.environ), before)
        self.prompt.assert_not_called()

    def test_only_selected_missing_credential_is_requested_and_configuration_stays_absent(self):
        result = self.prepare()
        self.answer.assert_called_once()
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")
        self.assertEqual(result["key_env"], "UNSLOTH_API_KEY")
        self.assertNotIn("auth_default", result)
        self.assertFalse(self.config.exists())
        self.assertNotIn("OMLX_API_KEY", self.store)

    def test_documented_default_is_reused_offline_without_prompt(self):
        self.profile["auth_default"] = "not-needed"
        self.assertEqual(self.prepare(), self.profile)
        self.prompt.assert_not_called()
        self.answer.assert_not_called()
        self.probe.assert_not_called()

    def test_saved_installer_preference_is_reused_without_prompt(self):
        self.profile.pop("key_env")
        credential_setup._write_defaults(self.config, [
            {"engine": "unsloth", "port": 8888, "default": "not-needed", "state": "unverified"}])
        result = self.prepare()
        self.assertEqual(result["auth_default"], "not-needed")
        self.prompt.assert_not_called()
        self.answer.assert_not_called()

    def test_explicit_personal_mode_does_not_inherit_stale_public_preference(self):
        credential_setup._write_defaults(self.config, [
            {"engine": "unsloth", "port": 8888, "default": "not-needed", "state": "unverified"}])
        result = self.prepare()
        self.assertNotIn("auth_default", result)
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")

    def test_keyless_choice_is_only_a_public_reference(self):
        self.answer.return_value = "1"
        self.assertEqual(self.prepare()["auth_default"], "not-needed")
        self.prompt.assert_not_called()
        self.assertEqual(self.store, {})

    def test_omlx_default_and_dwarfstar_require_no_personal_key(self):
        for engine in ("omlx", "dwarfstar"):
            with self.subTest(engine=engine):
                self.profile = {"engine": engine, "port": 8000}
                result = self.prepare()
                self.assertEqual(result["engine"], engine)
        self.prompt.assert_not_called()
        self.answer.assert_not_called()

    def test_matching_provider_credential_is_reused_without_copying_secret(self):
        source = self.root / "opencode.json"
        source.write_text(json.dumps({"provider": {"unsloth": {
            "options": {"baseURL": "http://127.0.0.1:8888/v1", "apiKey": "synthetic-private-key"},
            "models": {"model": {}}}}}))
        self.profile["opencode_auth"] = {"files": [str(source)], "provider": "unsloth", "model": "model", "port": 8888}
        self.assertEqual(self.prepare(), self.profile)
        self.prompt.assert_not_called()

    def test_active_verified_service_needs_no_question(self):
        self.store["UNSLOTH_API_KEY"] = "synthetic-private-key"
        self.prepare(active=True)
        self.probe.assert_called_once_with("unsloth", 8888, "synthetic-private-key")
        self.prompt.assert_not_called()

    def test_active_keyless_service_can_resolve_missing_reference_without_question(self):
        result = self.prepare(active=True)
        self.assertEqual(result["auth_default"], "not-needed")
        self.probe.assert_called_once_with("unsloth", 8888, "not-needed")
        self.prompt.assert_not_called()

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

    def test_rejected_default_requests_hidden_key_once_and_verifies_it(self):
        self.profile["auth_default"] = "not-needed"
        self.probe.side_effect = [{"state": "rejected"}, {"state": "verified"}]
        result = self.prepare(active=True)
        self.assertNotIn("auth_default", result)
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")
        self.answer.assert_not_called()

    def test_rejected_provider_key_falls_back_to_matching_keychain_without_question(self):
        source = self.root / "opencode.json"
        source.write_text(json.dumps({"provider": {"unsloth": {
            "options": {"baseURL": "http://127.0.0.1:8888/v1", "apiKey": "not-needed"},
            "models": {"model": {}}}}}))
        self.profile["auth_default"] = "not-needed"
        self.profile["opencode_auth"] = {"files": [str(source)], "provider": "unsloth", "model": "model", "port": 8888}
        self.store["UNSLOTH_API_KEY"] = "synthetic-private-key"
        self.probe.side_effect = [{"state": "rejected"}, {"state": "verified"}]
        result = self.prepare(active=True)
        self.assertNotIn("auth_default", result)
        self.assertNotIn("opencode_auth", result)
        self.assertEqual(self.probe.call_count, 2)
        self.prompt.assert_not_called()

    def test_wrong_new_key_preserves_configuration_and_never_echoes_response(self):
        self.profile["auth_default"] = "not-needed"
        self.probe.return_value = {"state": "rejected", "error": "synthetic-private-key"}
        with self.assertRaisesRegex(ValueError, "did not verify") as error:
            self.prepare(active=True)
        self.assertNotIn("synthetic-private-key", str(error.exception))
        self.assertFalse(self.config.exists())

    def test_rejected_environment_key_is_not_silently_overridden_by_keychain(self):
        with patch.dict(os.environ, {"UNSLOTH_API_KEY": "synthetic-private-key"}):
            self.probe.return_value = {"state": "rejected"}
            with self.assertRaisesRegex(ValueError, "environment credential was rejected"):
                self.prepare(active=True)
        self.prompt.assert_not_called()

    def test_occupied_foreign_or_unavailable_service_does_not_request_a_secret(self):
        self.profile["auth_default"] = "not-needed"
        for state in ("offline", "unsupported_response", "unknown"):
            with self.subTest(state=state):
                self.probe.return_value = {"state": state}
                with self.assertRaisesRegex(ValueError, "occupied port"):
                    self.prepare(active=True)
        self.prompt.assert_not_called()

    def test_noninteractive_missing_credentials_and_cancellation_stop_cleanly(self):
        with self.assertRaisesRegex(ValueError, "terminal"):
            runtime_auth.prepare(self.profile, interactive=False)
        self.answer.return_value = ""
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.prepare()
        self.prompt.assert_not_called()

    def test_invalid_bindings_are_rejected_before_credentials_or_network(self):
        self.profile["opencode_auth"] = {"files": [], "provider": "foreign", "model": "model", "port": 9999}
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.prepare()
        self.prompt.assert_not_called()
        self.probe.assert_not_called()

    def test_matching_route_with_malformed_files_never_requests_a_secret(self):
        for files in ([], ["relative.json"], "invalid", [str(self.root / "absent.json")]):
            with self.subTest(files=files):
                self.profile["opencode_auth"] = {"files": files, "provider": "unsloth", "model": "model", "port": 8888}
                with self.assertRaisesRegex(ValueError, "does not match"):
                    self.prepare()
        self.prompt.assert_not_called()
        self.probe.assert_not_called()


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

    def test_unchanged_auth_creates_no_backup(self):
        self.assertIsNone(runtime_auth.persist(self.config, "U", self.original, self.original))
        self.assertEqual(self.config.read_bytes(), self.raw)
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_changed_profile_is_not_overwritten(self):
        changed = copy.deepcopy(self.document)
        changed["profiles"]["U"]["port"] = 9999
        self.config.write_text(json.dumps(changed))
        before = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, "changed"):
            runtime_auth.persist(self.config, "U", self.original, self.effective)
        self.assertEqual(self.config.read_bytes(), before)

    def test_auth_update_cannot_rebind_another_engine_or_port(self):
        for change in ({"engine": "omlx"}, {"port": 9999}, {"opencode_model": "other/model"}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "same local service"):
                runtime_auth.persist(self.config, "U", self.original, dict(self.effective, **change))
        self.assertEqual(self.config.read_bytes(), self.raw)

    def test_symlink_and_invalid_auth_values_are_not_persisted(self):
        link = self.root / "link.json"
        link.symlink_to(self.config)
        with self.assertRaisesRegex(ValueError, "direct regular"):
            runtime_auth.persist(link, "U", self.original, self.effective)
        invalid = dict(self.effective, key_env="secret-key-value!")
        with self.assertRaisesRegex(ValueError, "credential variable"):
            runtime_auth.persist(self.config, "U", self.original, invalid)
        self.assertEqual(self.config.read_bytes(), self.raw)

    def test_replace_failure_preserves_config_and_backup(self):
        with patch("runtime_auth.os.replace", side_effect=OSError("synthetic failure")):
            with self.assertRaises(OSError):
                runtime_auth.persist(self.config, "U", self.original, self.effective)
        self.assertEqual(self.config.read_bytes(), self.raw)
        self.assertEqual(self.config.with_name("mac.json.bck").read_bytes(), self.raw)
        self.assertFalse(list(self.root.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
