"""Agent publication requires fresh files, paths, routes and weight bindings."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import setup_validation
import diagnostics
from test import test_discovery


class SetupValidationTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.launch()
        self.cfg = json.loads(self.fixture.cfg.read_text())
        self.report = json.loads(self.fixture.report.read_text())

    def result(self, cfg=None, report=None, *, include_evidence=False, defer_auth=False):
        self.fixture.cfg.write_text(json.dumps(self.cfg if cfg is None else cfg))
        self.fixture.report.write_text(json.dumps(self.report if report is None else report))
        return setup_validation.load_and_validate(
            self.fixture.cfg, self.fixture.report, include_evidence=include_evidence, defer_auth=defer_auth)[2]

    def profile_evidence(self, result, alias):
        index = list(self.cfg["profiles"]).index(alias) + 1
        return result["evidence"]["profiles"][str(index)]

    def test_valid_static_candidate_reads_no_history_and_executes_nothing(self):
        with patch("subprocess.Popen", side_effect=AssertionError("Unexpected execution")), \
                patch("socket.socket", side_effect=AssertionError("Unexpected network")), \
                patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
            cfg, report, result = setup_validation.load_and_validate(self.fixture.cfg, self.fixture.report)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["diagnostic_code"], 0)
        self.assertFalse(result["runtime_verified"])
        self.assertEqual(result["findings"], [])
        self.assertEqual(cfg, self.cfg)
        self.assertEqual(report, self.report)
        for value in ("local-secret", "private-key", str(self.fixture.home), "U_MG15"):
            self.assertNotIn(value, json.dumps(result))

    def test_evidence_is_opt_in_and_reuses_each_existing_weight_scan(self):
        baseline = self.result()
        self.assertNotIn("evidence", baseline)
        scan = setup_validation.model_inventory.scan
        with patch("setup_validation.model_inventory.scan", wraps=scan) as observed:
            result = self.result(include_evidence=True)
        evidence = result.pop("evidence")
        self.assertEqual(result, baseline)
        selected = {row["selected"] for row in self.report["profiles"].values()}
        self.assertEqual(observed.call_count, len(selected))
        self.assertEqual({str(call.args[0][0]) for call in observed.call_args_list}, selected)
        self.assertEqual(datetime.fromisoformat(evidence["checked_at"]).utcoffset(), timezone.utc.utcoffset(None))
        self.assertTrue(all(row["weights_checked"] and row["route_available"]
                            for row in evidence["profiles"].values()))

    def test_evidence_uses_fresh_weights_instead_of_recorded_metadata(self):
        selected = Path(self.report["profiles"]["X_I2M"]["selected"])
        (selected / "config.json").write_text(json.dumps({
            "model_type": "fresh-architecture", "quantization": {"bits": 6, "group_size": 64}}))
        (selected / "model.safetensors").write_bytes(b"fresh-weight-fixture")
        result = self.result(include_evidence=True)
        self.assertTrue(result["valid"], result)
        weights = self.profile_evidence(result, "X_I2M")["weights"]
        self.assertEqual(weights["bytes"], len(b"fresh-weight-fixture"))
        self.assertEqual(weights["metadata"]["architecture"], "fresh-architecture")
        self.assertEqual(weights["metadata"]["quantization"], {"bits": 6, "group_size": 64})
        self.assertEqual(weights["metadata"]["provenance"]["quantization.bits"], "quantization.bits")
        recorded = next(row for row in self.report["models"] if row["path"] == str(selected))
        self.assertEqual(recorded["metadata"]["architecture"], "demo")

    def test_evidence_distinguishes_scanned_missing_from_unchecked_weights(self):
        alias = "D_M5N"
        selected = Path(self.report["profiles"][alias]["selected"])
        selected.unlink()
        result = self.result(include_evidence=True)
        row = self.profile_evidence(result, alias)
        self.assertTrue(row["weights_checked"])
        self.assertIsNone(row["weights"])
        self.assertIn("weights_missing", result["issues"])
        self.report["profiles"][alias]["selected"] = "relative.gguf"
        result = self.result(include_evidence=True)
        row = self.profile_evidence(result, alias)
        self.assertFalse(row["weights_checked"])
        self.assertIsNone(row["weights"])
        self.report["profiles"][alias]["selected"] = str(selected)
        scan = setup_validation.model_inventory.scan

        def fail_selected(paths):
            if paths == [selected]:
                raise OSError("private-scan-error")
            return scan(paths)

        with patch("setup_validation.model_inventory.scan", side_effect=fail_selected):
            result = self.result(include_evidence=True)
        row = self.profile_evidence(result, alias)
        self.assertFalse(row["weights_checked"])
        self.assertIsNone(row["weights"])
        self.assertNotIn("private-scan-error", json.dumps(result))

    def test_evidence_filters_arbitrary_fields_paths_and_metadata(self):
        scan = setup_validation.model_inventory.scan

        def contaminated_scan(paths):
            rows = scan(paths)
            for row in rows:
                row.update(apiKey="private-injected-secret", aliases=["private-injected-secret"],
                           name="x" * 257)
                row["metadata"].update(
                    token="private-injected-secret", source="relative/private-injected-secret",
                    architecture="unsafe\x1b[31m", status="private-injected-secret",
                    quantization={"file_type": 32, "version": 2, "bits": True,
                                  "password": "private-injected-secret", "method": "unsafe\0method"},
                    provenance={"architecture": "private-injected-secret",
                                "quantization.file_type": "general.file_type",
                                "token": "private-injected-secret"})
            return rows

        with patch("setup_validation.model_inventory.scan", side_effect=contaminated_scan):
            result = self.result(include_evidence=True)
        self.assertTrue(result["valid"], result)
        payload = json.dumps(result)
        for value in ("private-injected-secret", "local-secret", "private-key", "unsafe", "x" * 257):
            self.assertNotIn(value, payload)
        weights = self.profile_evidence(result, "D_M5N")["weights"]
        self.assertIsNone(weights["name"])
        self.assertIsNone(weights["metadata"]["architecture"])
        self.assertIsNone(weights["metadata"]["source"])
        self.assertEqual(weights["metadata"]["status"], "unknown")
        self.assertEqual(weights["metadata"]["quantization"], {"file_type": 32, "version": 2})
        self.assertEqual(weights["metadata"]["provenance"], {"quantization.file_type": "general.file_type"})

    def test_evidence_records_mount_failure_and_current_route_availability(self):
        target = self.fixture.home / "mounted/oMLX.app/Contents/MacOS/omlx-cli"
        mount = self.fixture.home / "mounted"
        inspected = {"available": False, "mounted_volume": True,
                     "reason": "missing_mount_target", "target_path": str(target), "mount_point": str(mount)}
        with patch("omlx_installation.inspect_cli", return_value=inspected):
            result = self.result(include_evidence=True)
        row = self.profile_evidence(result, "X_I2M")
        self.assertEqual(row["executable"], {
            "available": False, "requires_mount": True, "reason": "missing_mount_target",
            "target_path": str(target), "mount_point": str(mount)})
        self.assertTrue(row["route_available"])
        self.assertIn("omlx_missing", result["issues"])
        self.fixture.providers["omlx"]["settings"]["baseURL"] = "http://127.0.0.1:8999/v1"
        self.fixture.update_config()
        inspected.update(reason="private-cli-error", target_path="relative", mount_point="bad\0path")
        with patch("omlx_installation.inspect_cli", return_value=inspected):
            result = self.result(include_evidence=True)
        row = self.profile_evidence(result, "X_I2M")
        self.assertFalse(row["route_available"])
        self.assertIsNone(row["executable"]["reason"])
        self.assertIsNone(row["executable"]["target_path"])
        self.assertIsNone(row["executable"]["mount_point"])
        self.assertNotIn("private-cli-error", json.dumps(result))

    def test_evidence_is_partial_when_configuration_cannot_be_read(self):
        _, _, result = setup_validation.load_and_validate(
            self.fixture.home / "missing.json", self.fixture.report, include_evidence=True)
        self.assertFalse(result["valid"])
        self.assertEqual(result["evidence"]["profiles"], {})
        self.assertIsNotNone(datetime.fromisoformat(result["evidence"]["checked_at"]).tzinfo)

    def test_missing_executable_and_cwd_do_not_pass_stale_complete_report(self):
        self.cfg["profiles"]["D_M5N"]["start"][0] = str(self.fixture.home / "missing/ds4-server")
        self.cfg["profiles"]["D_M5N"]["cwd"] = str(self.fixture.home / "missing")
        result = self.result()
        self.assertFalse(result["valid"])
        self.assertIn("dwarfstar_missing", result["issues"])
        self.assertTrue(any(f["field"] == "profiles.cwd" for f in result["findings"]))
        (self.fixture.home / "bin/opencode").unlink()
        self.assertIn("opencode_missing", self.result()["issues"])

    def test_weight_deletion_or_changed_runtime_binding_is_detected(self):
        selected = self.report["profiles"]["D_M5N"]["selected"]
        replacement = self.report["profiles"]["D_Q4"]["selected"]
        self.cfg["profiles"]["D_M5N"]["start"][2] = replacement
        result = self.result()
        self.assertFalse(result["valid"])
        self.assertTrue(any(f["field"] == "profiles.weights" for f in result["findings"]))
        self.cfg["profiles"]["D_M5N"]["start"][2] = selected
        Path(selected).unlink()
        self.assertIn("weights_missing", self.result()["issues"])

    def test_current_routes_are_read_again_instead_of_trusting_inventory(self):
        self.fixture.providers["ds4"]["settings"]["baseURL"] = "http://127.0.0.1:8999/v1"
        self.fixture.update_config()
        result = self.result()
        self.assertIn("route_missing", result["issues"])
        self.assertIn("dwarfstar_affected", result["issues"])

    def test_changed_profile_set_or_unconfirmed_report_is_rejected(self):
        report = copy.deepcopy(self.report)
        report["profiles"].pop("D_M5N")
        self.assertFalse(self.result(report=report)["valid"])
        report = copy.deepcopy(self.report)
        report["configured"] = False
        self.assertFalse(self.result(report=report)["valid"])

    def test_nonlocal_duplicate_or_mismatched_startup_endpoints_are_rejected(self):
        original = self.cfg["profiles"]["D_M5N"]["start"][:]
        for flags in (["--host", "0.0.0.0"], ["--port", "8999"], ["--host=127.0.0.1"]):
            with self.subTest(flags=flags):
                self.cfg["profiles"]["D_M5N"]["start"] = original + flags
                result = self.result()
                self.assertFalse(result["valid"])
                self.assertTrue(any(f["field"] == "profiles.start.endpoint" for f in result["findings"]))

    def test_literal_credentials_are_rejected_without_being_echoed(self):
        secret = "private-agent-credential"
        self.cfg["profiles"]["D_M5N"]["start"].extend(["--api-key", secret])
        self.cfg["profiles"]["D_M5N"]["apiKey"] = secret
        result = self.result()
        self.assertFalse(result["valid"])
        self.assertNotIn(secret, json.dumps(result))
        self.assertTrue(any(f["field"] == "configuration.credentials" for f in result["findings"]))

    def test_failed_credential_reference_is_reported_without_value_or_name(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        result = self.result()
        self.assertIn("credential_unavailable", result["issues"])
        self.assertNotIn("PRIVATE_UNAVAILABLE_VARIABLE", json.dumps(result))

    def test_auth_availability_can_be_deferred_without_resolving_any_secret(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        self.assertFalse(self.result()["valid"])
        with patch("credential_store.resolve", side_effect=AssertionError("Unexpected credential lookup")), \
                patch("local_providers.resolve_credential", side_effect=AssertionError("Unexpected credential lookup")):
            result = self.result(defer_auth=True)
        self.assertTrue(result["valid"], result)
        self.assertEqual(result["diagnostic_code"], 0)
        self.assertFalse(result["runtime_verified"])
        self.assertTrue(result["deferred_auth"])
        self.assertTrue(any(row["kind"] == "deferred_auth" for row in result["warnings"]))
        self.assertNotIn("PRIVATE_UNAVAILABLE_VARIABLE", json.dumps(result))

    def test_auth_only_incomplete_report_is_preserved_and_can_be_deferred(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        report = copy.deepcopy(self.report)
        report.update(configured=False, issues=["credential_unavailable", "omlx_affected"],
                      diagnostic_code=diagnostics.encode(["credential_unavailable", "omlx_affected"]),
                      auth_missing={"X_I2M": "Credential unavailable"})
        report["profiles"]["X_I2M"]["issues"] = ["credential_unavailable"]
        self.assertFalse(self.result(report=report)["valid"])
        result = self.result(report=report, defer_auth=True)
        self.assertTrue(result["valid"], result)
        self.assertEqual(json.loads(self.fixture.report.read_text()), report)
        report["issues"].append("weights_missing")
        report["diagnostic_code"] = diagnostics.encode(report["issues"])
        self.assertFalse(self.result(report=report, defer_auth=True)["valid"])

    def test_deferred_auth_never_accepts_malformed_declarations_or_literal_secrets(self):
        alias = "X_I2M"
        cases = []
        for field, value in (("key_env", "invalid secret name"), ("auth_default", "private-value"),
                             ("apiKey", "private-value")):
            cfg = copy.deepcopy(self.cfg)
            cfg["profiles"][alias][field] = value
            cases.append(cfg)
        for field, value in (("port", 8999), ("files", ["relative.json"]), ("extra", "private-value")):
            cfg = copy.deepcopy(self.cfg)
            cfg["profiles"][alias]["opencode_auth"][field] = value
            cases.append(cfg)
        cfg = copy.deepcopy(self.cfg)
        cfg["profiles"][alias]["start"].extend(["--api-key", "private-value"])
        cases.append(cfg)
        for cfg in cases:
            with self.subTest(profile=cfg["profiles"][alias]):
                result = self.result(cfg, defer_auth=True)
                self.assertFalse(result["valid"], result)
                self.assertNotIn("private-value", json.dumps(result))

    def test_deferred_auth_does_not_accept_unsupported_provider_expression(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{unsupported:private-value}"
        self.fixture.update_config()
        result = self.result(defer_auth=True)
        self.assertFalse(result["valid"], result)
        self.assertTrue(any(row["field"] == "profiles.authentication" for row in result["findings"]))
        self.assertNotIn("private-value", json.dumps(result))

    def test_backend_phase_and_control_character_errors_are_structural_failures(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["backend"] = "cpu"
        cfg["fallbacks"] = {"P1": "not-a-profile"}
        cfg["checks"] = [["test\0hidden"]]
        result = self.result(cfg)
        self.assertIn("config_invalid", result["issues"])
        self.assertIn("checks_missing", result["issues"])

    def test_input_links_missing_oversized_and_nonobject_files_are_rejected(self):
        f = self.fixture
        link = f.home / "candidate-link.json"
        link.symlink_to(f.cfg)
        self.assertFalse(setup_validation.validate(link, f.report)["valid"])
        self.assertFalse(setup_validation.validate(f.home / "missing.json", f.report)["valid"])
        for content in ('[]', '{"profiles":{},"profiles":{}}', '{"x": NaN}'):
            f.cfg.write_text(content)
            self.assertFalse(setup_validation.validate(f.cfg, f.report)["valid"])
        f.cfg.write_bytes(b" " * (8 * 1024 * 1024 + 1))
        self.assertFalse(setup_validation.validate(f.cfg, f.report)["valid"])

    def test_deep_json_returns_a_structural_failure_without_traceback(self):
        self.fixture.report.write_text('{"nested":' * 600 + 'null' + '}' * 600)
        result = setup_validation.validate(self.fixture.cfg, self.fixture.report)
        self.assertFalse(result["valid"])
        self.assertIn("config_invalid", result["issues"])

    def test_custom_source_without_credentials_is_rechecked(self):
        source = self.fixture.home / "custom-opencode.json"
        self.fixture.config.rename(source)
        providers = self.fixture.providers
        for provider in providers.values():
            provider["settings"].pop("apiKey", None)
        source.write_text(json.dumps({"providers": providers}))
        for profile in self.cfg["profiles"].values():
            profile.pop("opencode_auth", None)
            profile.pop("key_env", None)
        self.report["opencode_config_files"] = [str(source)]
        self.assertTrue(self.result()["valid"])
        source.unlink()
        self.assertIn("route_missing", self.result()["issues"])

    def test_verified_startup_tuning_does_not_invalidate_weight_identity(self):
        self.cfg["profiles"]["D_M5N"]["start"].extend(["--ssd-streaming", "--mtp", "--ssd-streaming-cache-experts", "8"])
        self.assertTrue(self.result()["valid"])

    def test_scaffold_marker_is_not_a_completed_candidate(self):
        self.cfg["_setup"] = {"state": "awaiting_agent", "schema": "smoa-scaffold-v1"}
        result = self.result()
        self.assertFalse(result["valid"])
        self.assertTrue(any(f["field"] == "configuration._setup" for f in result["findings"]))

    def test_explicit_custom_server_name_is_allowed_but_canonical_cli_is_not(self):
        custom = self.fixture.home / "bin/my-http-server"
        custom.write_text("#!/bin/sh\nexit 33\n")
        custom.chmod(0o700)
        for profile in self.cfg["profiles"].values():
            if profile["engine"] == "dwarfstar":
                profile["start"][0] = str(custom)
        self.report["binaries"]["dwarfstar"] = str(custom)
        self.assertTrue(self.result()["valid"])
        cli = custom.with_name("ds4")
        custom.rename(cli)
        for profile in self.cfg["profiles"].values():
            if profile["engine"] == "dwarfstar":
                profile["start"][0] = str(cli)
        self.report["binaries"]["dwarfstar"] = str(cli)
        self.assertFalse(self.result()["valid"])

    def test_omlx_gui_is_rejected_and_app_cli_can_be_validated(self):
        folder = self.fixture.home / "Applications/oMLX.app/Contents/MacOS"
        folder.mkdir(parents=True)
        cli = folder / "omlx-cli"
        cli.write_text("#!/bin/sh\nexit 33\n")
        cli.chmod(0o700)
        self.cfg["profiles"]["X_I2M"]["start"][0] = str(cli)
        self.report["binaries"]["omlx"] = str(cli)
        with patch("omlx_installation.inspect_cli", return_value={"available": True, "mounted_volume": False}):
            self.assertTrue(self.result()["valid"])
        gui = folder / "oMLX"
        cli.rename(gui)
        self.cfg["profiles"]["X_I2M"]["start"][0] = str(gui)
        self.report["binaries"]["omlx"] = str(gui)
        self.assertFalse(self.result()["valid"])

    def test_mounted_cli_warning_and_unavailable_shim_are_distinct(self):
        with patch("omlx_installation.inspect_cli", return_value={"available": True, "mounted_volume": True}):
            result = self.result()
        self.assertTrue(result["valid"])
        self.assertTrue(any(warning["kind"] == "mounted_volume" for warning in result["warnings"]))
        with patch("omlx_installation.inspect_cli", return_value={"available": False, "mounted_volume": False}):
            result = self.result()
        self.assertIn("omlx_missing", result["issues"])


if __name__ == "__main__":
    unittest.main()
