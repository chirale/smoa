"""Synthetic credential sources, terminal answers, probes and Keychain."""
import argparse
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

import credential_probe
import credential_setup


class CredentialSetupTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("credential_setup.sys.platform", "darwin"))
        self.enterContext(patch("credential_setup.sys.stdin.isatty", return_value=True))
        self.stderr = self.enterContext(patch("credential_setup.sys.stderr", io.StringIO()))
        self.enterContext(patch.object(self.stderr, "isatty", return_value=True))
        self.enterContext(patch("pathlib.Path.home", return_value=self.root))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.store = {}
        self.read = self.enterContext(patch("credential_setup.credential_store.read", side_effect=self.store.get))
        self.write = self.enterContext(patch("credential_setup.credential_store.write", side_effect=self.store.__setitem__))
        self.prompt = self.enterContext(patch("credential_setup.credential_store.prompt", side_effect=self.save_prompt))
        self.probe = self.enterContext(patch("credential_probe.probe", return_value={"state": "verified"}))
        self.answer = self.enterContext(patch("builtins.input", return_value="2"))
        self.cfg = self.root / "mac.json"
        self.provider = self.root / ".config/opencode/opencode.json"
        self.provider.parent.mkdir(parents=True)
        self.args = argparse.Namespace(config=self.cfg, repo=self.root, set_name=None)

    def save_prompt(self, name):
        self.store[name] = "synthetic-input-secret"
        return True

    def configure(self, engine="unsloth", **extra):
        # Isolate a service's path while the other supported service already
        # has its own saved key. Whole-menu tests start with an empty store.
        for other, variable in (("unsloth", "UNSLOTH_API_KEY"), ("omlx", "OMLX_API_KEY")):
            if engine in {"unsloth", "omlx"} and other != engine:
                self.store[variable] = "saved-other-service-key"
        profile = dict(engine=engine, port=8888, opencode_model=f"{engine}/coder", **extra)
        self.cfg.write_text(json.dumps({"profiles": {"selected": profile}}))
        return profile

    def route(self, engine="unsloth", value="synthetic-provider-secret", port=8888):
        options = dict(baseURL=f"http://127.0.0.1:{port}/v1")
        if value is not None:
            options["apiKey"] = value
        self.provider.write_text(json.dumps({"provider": {engine: {
            "options": options, "models": {"coder": {}}}}}))

    def run_setup(self):
        self.assertEqual(credential_setup.main(self.args), 0)
        for secret in ("synthetic-input-secret", "synthetic-provider-secret", "synthetic-settings-secret"):
            self.assertNotIn(secret, self.stderr.getvalue())

    def test_existing_keychain_never_prompts(self):
        self.configure()
        self.store["UNSLOTH_API_KEY"] = "saved-secret"
        self.run_setup()
        self.prompt.assert_not_called()
        self.answer.assert_not_called()
        self.write.assert_not_called()
        output = self.stderr.getvalue()
        self.assertIn("1/2 — Unsloth Studio", output)
        self.assertIn("2/2 — oMLX", output)
        self.assertEqual(output.count("already in macOS Keychain"), 2)

    def test_missing_unsloth_offers_full_access_key_and_documented_default(self):
        self.configure()
        self.run_setup()
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")
        self.assertIn("full access", self.stderr.getvalue())
        self.assertIn("not-needed", self.stderr.getvalue())

    def test_skipped_required_key_stops(self):
        self.configure()
        self.prompt.side_effect = None
        self.prompt.return_value = False
        with self.assertRaisesRegex(ValueError, "required API key"):
            credential_setup.main(self.args)

    def test_first_run_without_installations_offers_and_saves_both_defaults(self):
        self.args.config = None
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        target = self.root / ".config/smoa/mac.json"
        self.assertEqual(self.answer.call_count, 2)
        self.assertEqual(credential_setup.read_defaults(target), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified"),
            dict(engine="omlx", port=8000, default="omlx", state="unverified")])
        self.assertIn("Use keyless access (client placeholder: not-needed; full scope must be enabled)",
                      self.stderr.getvalue())
        self.assertIn("client placeholder: omlx", self.stderr.getvalue())
        self.assertNotIn("default verified", self.stderr.getvalue())
        self.prompt.assert_not_called()
        self.write.assert_not_called()
        self.answer.reset_mock()
        self.run_setup()
        self.answer.assert_not_called()

    def test_selected_dwarfstar_still_offers_both_services_without_personal_keys(self):
        self.configure("dwarfstar")
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.assertEqual(self.answer.call_count, 2)
        self.assertEqual({row["engine"] for row in credential_setup.read_defaults(self.cfg)}, {"unsloth", "omlx"})
        self.assertIn("DwarfStar: no personal API key required", self.stderr.getvalue())
        self.assertIn("DFlash: no separate API key", self.stderr.getvalue())
        self.prompt.assert_not_called()

    def test_omlx_without_auth_offers_documented_public_default(self):
        self.configure("omlx")
        self.route("omlx", value=None)
        self.answer.return_value = "1"
        self.run_setup()
        self.prompt.assert_not_called()
        self.probe.assert_called_once_with("omlx", 8888, "omlx")
        self.assertIn("without an API key (server default; client placeholder: omlx)", self.stderr.getvalue())
        self.assertIn(credential_probe.SOURCES["omlx"], self.stderr.getvalue())

    def test_active_and_offline_services_keep_separate_verification_results(self):
        self.answer.return_value = "1"
        self.probe.side_effect = lambda engine, port, key: {
            "state": "verified" if engine == "unsloth" else "offline"}
        self.run_setup()
        rows = credential_setup.read_defaults(self.cfg)
        self.assertEqual([(row["engine"], row["state"]) for row in rows],
                         [("unsloth", "verified"), ("omlx", "unverified")])
        self.assertEqual(self.probe.call_args_list,
                         [call("unsloth", 8888, "not-needed"), call("omlx", 8000, "omlx")])

    def test_questions_are_sequential_and_each_answer_applies_to_one_engine(self):
        seen = []

        def answer():
            seen.append(self.stderr.getvalue())
            return "1" if len(seen) == 1 else "2"

        self.answer.side_effect = answer
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.assertEqual(len(seen), 2)
        self.assertIn("1/2 — Unsloth Studio", seen[0])
        self.assertNotIn("2/2 — oMLX", seen[0])
        self.assertIn("2/2 — oMLX", seen[1])
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])
        self.prompt.assert_called_once_with("OMLX_API_KEY")
        self.assertNotIn("UNSLOTH_API_KEY", self.store)

    def test_existing_keychain_skips_only_its_service(self):
        self.store["UNSLOTH_API_KEY"] = "saved-secret"
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.assertEqual(self.answer.call_count, 1)
        self.probe.assert_called_once_with("omlx", 8000, "omlx")
        self.assertIn("1/2 — Unsloth Studio", self.stderr.getvalue())
        self.assertIn("already in macOS Keychain", self.stderr.getvalue())
        self.assertNotIn("Unsloth Studio: choose authentication", self.stderr.getvalue())
        self.assertIn("2/2 — oMLX", self.stderr.getvalue())
        self.assertIn("oMLX: choose authentication", self.stderr.getvalue())
        self.prompt.assert_not_called()

    def test_explicit_omlx_variable_still_requires_choice(self):
        self.configure("omlx", key_env="OMLX_API_KEY")
        self.run_setup()
        self.prompt.assert_called_once_with("OMLX_API_KEY")

    def test_provider_key_is_copied_only_after_local_confirmation(self):
        self.configure()
        self.route()
        before = self.provider.read_bytes()
        self.answer.return_value = "3"
        self.run_setup()
        self.write.assert_called_once_with("UNSLOTH_API_KEY", "synthetic-provider-secret")
        self.assertEqual(self.provider.read_bytes(), before)
        self.assertIn("original source", self.stderr.getvalue())
        self.assertIn("{env:UNSLOTH_API_KEY}", self.stderr.getvalue())
        self.prompt.assert_not_called()

    def test_cancel_stops_without_writing(self):
        self.configure()
        self.route()
        self.answer.return_value = ""
        with self.assertRaisesRegex(ValueError, "cancelled"):
            credential_setup.main(self.args)
        self.write.assert_not_called()

    def test_exact_provider_variable_is_requested(self):
        self.configure()
        self.route(value="{env:ACTUAL_KEY}")
        self.run_setup()
        self.prompt.assert_called_once_with("ACTUAL_KEY")

    def test_other_port_credential_is_never_copied(self):
        self.configure()
        self.route(port=8999)
        self.run_setup()
        self.write.assert_not_called()
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")

    def test_omlx_settings_key_is_offered_without_modification(self):
        self.configure("omlx")
        settings = self.root / ".omlx/settings.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"auth": {"api_key": "synthetic-settings-secret"}}))
        before = settings.read_bytes()
        self.answer.return_value = "3"
        self.run_setup()
        self.write.assert_called_once_with("OMLX_API_KEY", "synthetic-settings-secret")
        self.assertEqual(settings.read_bytes(), before)

    def test_bad_settings_error_does_not_echo_content(self):
        self.configure("omlx")
        settings = self.root / ".omlx/settings.json"
        settings.parent.mkdir()
        settings.write_text('{"synthetic-settings-secret": broken')
        with self.assertRaisesRegex(ValueError, "oMLX authentication") as error:
            credential_setup.main(self.args)
        self.assertNotIn("synthetic-settings-secret", str(error.exception))

    def test_noninteractive_command_rejects_before_reading_keychain(self):
        with patch("credential_setup.sys.stdin.isatty", return_value=False), self.assertRaisesRegex(ValueError, "interactive terminal"):
            credential_setup.main(self.args)
        self.read.assert_not_called()

    def test_explicit_set_rotates_without_inspecting_sources(self):
        self.args.set_name = "CUSTOM_KEY"
        self.store["CUSTOM_KEY"] = "previous-secret"
        self.run_setup()
        self.prompt.assert_called_once_with("CUSTOM_KEY")
        self.read.assert_not_called()

    def test_other_platform_is_rejected(self):
        with patch("credential_setup.sys.platform", "win32"), self.assertRaisesRegex(ValueError, "native macOS"):
            credential_setup.main(self.args)
        self.read.assert_not_called()

    def test_successful_read_only_probe_records_verified_public_default(self):
        self.configure()
        self.route(value="not-needed")
        self.answer.return_value = "1"
        self.run_setup()
        self.probe.assert_called_once_with("unsloth", 8888, "not-needed")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="unsloth", port=8888, default="not-needed", state="verified")])
        self.prompt.assert_not_called()
        self.write.assert_not_called()

    def test_rejected_default_is_saved_as_unverified_without_response_content(self):
        self.configure()
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "rejected", "untrusted": "synthetic-response-secret"}
        self.run_setup()
        self.assertIn("API access rejected", self.stderr.getvalue())
        self.assertIn("full scope explicitly enabled", self.stderr.getvalue())
        self.assertNotIn("synthetic-response-secret", self.stderr.getvalue())
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])
        self.prompt.assert_not_called()
        self.write.assert_not_called()

    def test_offline_default_is_saved_as_explicit_unverified_choice(self):
        self.configure()
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])
        self.assertNotIn("default verified", self.stderr.getvalue())
        self.prompt.assert_not_called()

    def test_unverified_saved_choice_is_rechecked_without_prompt(self):
        self.configure()
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.answer.reset_mock()
        self.probe.return_value = {"state": "verified"}
        self.run_setup()
        self.answer.assert_not_called()
        self.assertEqual(credential_setup.read_defaults(self.cfg)[0]["state"], "verified")

    def test_explicit_config_default_can_remain_offline(self):
        self.configure(auth_default="not-needed")
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.answer.assert_not_called()
        self.prompt.assert_not_called()
        self.assertEqual(credential_setup.read_defaults(self.cfg)[0]["state"], "unverified")

    def test_unsupported_response_saves_unverified_default_choice(self):
        self.configure()
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "unsupported_response"}
        self.run_setup()
        self.assertIn("API response not recognized", self.stderr.getvalue())
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])

    def test_unsloth_verification_failure_never_blocks_omlx_or_saved_preferences(self):
        self.configure("dwarfstar")
        before = self.cfg.read_bytes()
        self.answer.return_value = "1"
        for state in ("rejected", "unsupported_response"):
            with self.subTest(state=state):
                self.cfg.with_suffix(".credentials.json").unlink(missing_ok=True)
                self.answer.reset_mock()
                self.probe.reset_mock()
                self.probe.side_effect = lambda engine, port, key: {
                    "state": state if engine == "unsloth" else "offline"}
                self.run_setup()
                self.assertEqual(self.answer.call_count, 2)
                self.assertEqual(self.probe.call_args_list, [
                    call("unsloth", 8888, "not-needed"), call("omlx", 8000, "omlx")])
                self.assertEqual(credential_setup.read_defaults(self.cfg), [
                    dict(engine="unsloth", port=8888, default="not-needed", state="unverified"),
                    dict(engine="omlx", port=8000, default="omlx", state="unverified")])
                self.answer.reset_mock()
                self.probe.reset_mock()
                self.run_setup()
                # The failed live check offers a chance to change the choice;
                # keeping it does not probe twice or prevent the oMLX recheck.
                self.answer.assert_called_once()
                self.assertEqual(self.probe.call_args_list, [
                    call("unsloth", 8888, "not-needed"), call("omlx", 8000, "omlx")])
                self.assertEqual(self.cfg.read_bytes(), before)
        self.assertIn("2/2 — oMLX", self.stderr.getvalue())
        self.prompt.assert_not_called()
        self.write.assert_not_called()

    def test_failed_saved_default_can_be_replaced_with_personal_key(self):
        self.configure()
        credential_setup._write_defaults(self.cfg, [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])
        self.probe.return_value = {"state": "rejected"}
        self.run_setup()
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [])
        self.prompt.reset_mock()
        self.answer.reset_mock()
        self.probe.reset_mock()
        self.run_setup()
        self.prompt.assert_not_called()
        self.answer.assert_not_called()
        self.probe.assert_not_called()

    def test_failed_profile_default_can_be_replaced_without_editing_config(self):
        self.configure(auth_default="not-needed")
        before = self.cfg.read_bytes()
        self.probe.return_value = {"state": "rejected"}
        self.run_setup()
        self.prompt.assert_called_once_with("UNSLOTH_API_KEY")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [])
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertIn("replace its auth_default with the key_env reference UNSLOTH_API_KEY",
                      self.stderr.getvalue())

    def test_existing_personal_credential_replaces_failed_default_only_after_consent(self):
        self.configure()
        self.route()
        before = self.provider.read_bytes()
        credential_setup._write_defaults(self.cfg, [
            dict(engine="unsloth", port=8888, default="not-needed", state="unverified")])
        self.probe.return_value = {"state": "rejected"}
        self.answer.return_value = "3"
        self.run_setup()
        self.write.assert_called_once_with("UNSLOTH_API_KEY", "synthetic-provider-secret")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [])
        self.assertEqual(self.provider.read_bytes(), before)

    def test_personal_key_clears_same_engine_defaults_from_older_ports(self):
        profile = self.configure("omlx")
        profile["port"] = 11436
        self.cfg.write_text(json.dumps({"profiles": {"selected": profile}}))
        other_default = dict(engine="unsloth", port=8888, default="not-needed", state="verified")
        credential_setup._write_defaults(self.cfg, [other_default,
            dict(engine="omlx", port=8000, default="omlx", state="verified")])
        self.probe.return_value = {"state": "rejected"}
        self.run_setup()
        self.prompt.assert_called_once_with("OMLX_API_KEY")
        self.probe.assert_called_once_with("omlx", 11436, "omlx")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [other_default])
        self.answer.reset_mock()
        self.prompt.reset_mock()
        self.probe.reset_mock()
        self.run_setup()
        self.answer.assert_not_called()
        self.prompt.assert_not_called()
        self.probe.assert_not_called()
        self.assertEqual(credential_setup.read_defaults(self.cfg), [other_default])

    def test_unknown_probe_result_is_unverified_and_never_echoed(self):
        self.configure()
        self.answer.return_value = "1"
        self.probe.return_value = {"state": ["synthetic-response-secret"],
                                   "body": "synthetic-response-secret"}
        self.run_setup()
        self.assertIn("API access not verified", self.stderr.getvalue())
        self.assertNotIn("synthetic-response-secret", self.stderr.getvalue())
        self.assertNotIn("synthetic-response-secret", self.cfg.with_suffix(".credentials.json").read_text())
        self.assertEqual(credential_setup.read_defaults(self.cfg)[0]["state"], "unverified")

    def test_explicit_config_default_is_verified_without_requesting_a_key(self):
        self.configure(auth_default="not-needed")
        self.store["UNSLOTH_API_KEY"] = "old-personal-key"
        self.run_setup()
        self.probe.assert_called_once_with("unsloth", 8888, "not-needed")
        self.answer.assert_not_called()
        self.assertNotIn(call("UNSLOTH_API_KEY"), self.read.call_args_list)

    def test_invalid_config_default_never_echoes_value(self):
        self.configure(auth_default="private-value")
        with self.assertRaisesRegex(ValueError, "unsupported") as error:
            credential_setup.main(self.args)
        self.assertNotIn("private-value", str(error.exception))

    def test_verified_choice_is_reused_for_exact_engine_and_port(self):
        self.configure()
        self.answer.return_value = "1"
        self.run_setup()
        self.answer.reset_mock()
        self.probe.reset_mock()
        self.run_setup()
        self.answer.assert_not_called()
        self.probe.assert_not_called()
        self.assertIn("Using saved default 'not-needed'", self.stderr.getvalue())

    def test_default_preference_follows_new_port_without_reusing_verification(self):
        self.configure("omlx")
        credential_setup._write_defaults(self.cfg, [
            dict(engine="omlx", port=8000, default="omlx", state="verified")])
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.answer.assert_not_called()
        self.probe.assert_called_once_with("omlx", 8888, "omlx")
        self.assertEqual(credential_setup.read_defaults(self.cfg), [
            dict(engine="omlx", port=8000, default="omlx", state="verified"),
            dict(engine="omlx", port=8888, default="omlx", state="unverified")])

    def test_missing_service_uses_its_known_route_before_fallback_port(self):
        self.configure("dwarfstar")
        self.route("omlx", value=None, port=11436)
        self.answer.return_value = "1"
        self.probe.return_value = {"state": "offline"}
        self.run_setup()
        self.assertEqual(self.probe.call_args_list,
                         [call("unsloth", 8888, "not-needed"), call("omlx", 11436, "omlx")])

    def test_public_choices_reject_secret_or_unknown_fields(self):
        self.cfg.with_suffix(".credentials.json").write_text(json.dumps({
            "schema": "smoa-credential-defaults-v1", "defaults": [{
                "engine": "unsloth", "port": 8888, "default": "private-value", "state": "verified"}]}))
        with self.assertRaisesRegex(ValueError, "public credential choices") as error:
            credential_setup.read_defaults(self.cfg)
        self.assertNotIn("private-value", str(error.exception))

    def test_public_choices_allow_symlinked_parent_directory(self):
        # Emulate /var -> /private/var without requiring symlink privileges on
        # Windows-hosted test runtimes, some of which copy instead of linking.
        folder = self.root / "config-folder"
        folder.mkdir()
        config = folder / "mac.json"
        rows = [dict(engine="omlx", port=8000, default="omlx", state="unverified")]
        with patch.object(Path, "is_symlink", lambda path: path == folder):
            credential_setup._write_defaults(config, rows)
        self.assertEqual(credential_setup.read_defaults(config), rows)
        self.assertTrue((folder / "mac.credentials.json").is_file())

    def test_public_choices_reject_destination_symlink(self):
        link = self.cfg.with_suffix(".credentials.json")
        link.write_text("unrelated content")
        rows = [dict(engine="omlx", port=8000, default="omlx", state="unverified")]
        with patch.object(Path, "is_symlink", lambda path: path == link), \
                self.assertRaisesRegex(ValueError, "direct regular-file path"):
            credential_setup._write_defaults(self.cfg, rows)
        self.assertEqual(link.read_text(), "unrelated content")

    def test_command_arguments(self):
        parser = argparse.ArgumentParser()
        credential_setup.add_command(parser.add_subparsers(dest="mode"))
        result = parser.parse_args(["credentials", "--set", "CUSTOM_KEY"])
        self.assertEqual(result.set_name, "CUSTOM_KEY")
        self.assertIsNone(result.config)
        self.assertFalse(result.all_supported)
        explicit = parser.parse_args(["credentials", "--all-supported"])
        self.assertTrue(explicit.all_supported)


if __name__ == "__main__":
    unittest.main()
