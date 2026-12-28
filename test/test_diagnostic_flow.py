"""Shareable diagnostic codes from synthetic discovery and configuration."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import diagnostics
import discovery
import smoa
from test import test_discovery


class DiagnosticFlowTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def inventory(self, *args):
        report = json.loads(self.fixture.launch("--inventory-only", *args))
        self.assertEqual(diagnostics.decode(report["diagnostic_code"]), report["issues"])
        return report, set(report["issues"])

    def test_complete_discovery_prints_zero_and_saves_code(self):
        output = self.fixture.launch()
        report = json.loads(self.fixture.report.read_text())
        self.assertEqual(report["diagnostic_code"], 0)
        self.assertEqual(report["issues"], [])
        self.assertIn("SMoA diagnostic code: 0", output)
        self.assertNotIn("BEGIN SMOA SUPPORT PROMPT", output)

    def test_incomplete_discovery_prints_one_code_specific_prompt_without_credentials(self):
        f = self.fixture
        f.providers["unsloth"]["settings"].pop("apiKey")
        f.update_config()
        output = f.launch()
        report = json.loads(f.report.read_text())
        self.assertEqual(output.count("BEGIN SMOA SUPPORT PROMPT"), 1)
        prompt = output.split("--- BEGIN SMOA SUPPORT PROMPT ---\n", 1)[1].split("\n--- END", 1)[0]
        self.assertEqual(prompt, diagnostics.support_prompt(report["diagnostic_code"]))
        for secret in ("local-secret", "private-key", str(f.home), "UNSLOTH_API_KEY"):
            self.assertNotIn(secret, prompt)

    def test_ambiguity_and_missing_weights_have_distinct_codes(self):
        f = self.fixture
        f.create_gguf("Studio models/Muse-Glimmer-1.5-Q8.gguf")
        f.providers["unsloth"]["models"] = {"Muse-Glimmer-1.5": {}}
        f.update_config()
        report, issues = self.inventory("--models", f.home / "Studio models")
        self.assertIn("weights_ambiguous", issues)
        self.assertIn("unsloth_affected", issues)
        self.assertNotIn("weights_missing", issues)
        (f.home / "Studio models/Muse-Glimmer-1.5-Q8.gguf").unlink()
        (f.home / "Studio models/Muse-Glimmer-1.5-Q4.gguf").unlink()
        other, issues = self.inventory()
        self.assertIn("weights_missing", issues)
        self.assertNotIn("weights_ambiguous", issues)
        self.assertNotEqual(report["diagnostic_code"], other["diagnostic_code"])

    def test_combines_both_missing_environment_credentials(self):
        f = self.fixture
        for engine in ("unsloth", "omlx"):
            f.providers[engine]["settings"].pop("apiKey")
        f.update_config()
        report, issues = self.inventory()
        self.assertEqual(issues, {"env_missing", "unsloth_affected", "omlx_affected"})
        self.assertFalse(report["configured"])
        number = str(report["diagnostic_code"])
        self.assertNotIn(str(f.home), number)
        self.assertNotIn("local-secret", number)

    def test_opencode_credential_failure_has_separate_code(self):
        f = self.fixture
        f.providers["omlx"]["settings"]["apiKey"] = "{env:UNAVAILABLE_TEST_KEY}"
        f.update_config()
        _, issues = self.inventory()
        self.assertEqual(issues, {"credential_unavailable", "omlx_affected"})

    def test_history_diagnostics_require_authorized_history_and_an_issue(self):
        f = self.fixture
        (f.home / ".zsh_history").unlink()
        _, issues = self.inventory()
        self.assertIn("history_missing", issues)
        _, issues = self.inventory("--no-history")
        self.assertNotIn("history_missing", issues)
        self.assertNotIn("history_unrecognized", issues)

    def test_existing_config_diagnosis_is_static_and_does_not_echo_values(self):
        f = self.fixture
        f.cfg.write_text(json.dumps({"profiles": {
            "one": {"engine": "omlx", "model": "CHANGE_PRIVATE_NAME", "key_env": "OMLX_API_KEY"},
            "two": {"engine": "unsloth", "model": "CHANGE_OTHER", "key_env": "UNSLOTH_API_KEY"}},
            "repository": "CHANGE_REPOSITORY", "checks": []}))
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("subprocess.Popen", side_effect=AssertionError), \
                patch("history_hints.collect", side_effect=AssertionError):
            code = discovery.diagnose(f.cfg)
        issues = set(diagnostics.decode(code))
        self.assertEqual(output.getvalue().count("BEGIN SMOA SUPPORT PROMPT"), 1)
        self.assertTrue({"placeholders", "env_missing", "repository_missing", "checks_missing",
                         "omlx_affected", "unsloth_affected"}.issubset(issues))
        for private in ("PRIVATE_NAME", "UNSLOTH_API_KEY", str(f.home), "local-secret"):
            self.assertNotIn(private, output.getvalue())

    def test_diagnose_missing_invalid_and_decode_without_metal(self):
        f = self.fixture
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(diagnostics.decode(discovery.diagnose(f.cfg)), ["config_missing"])
            f.cfg.write_text("invalid json")
            self.assertEqual(diagnostics.decode(discovery.diagnose(f.cfg)), ["config_invalid"])
            with patch.object(sys, "argv", ["smoa.py", "decode", "1008392832"]), \
                    patch("metal.require_host", side_effect=AssertionError):
                smoa.main()
        self.assertIn("1008392832", output.getvalue())

    def test_runtime_credential_error_includes_engine_and_category(self):
        with self.assertRaises(diagnostics.DiagnosticError) as error:
            smoa.profile_key({"engine": "omlx", "key_env": "UNAVAILABLE_TEST_KEY"})
        self.assertEqual(set(diagnostics.decode(error.exception.code)), {"env_missing", "omlx_affected"})
        self.assertIn(str(error.exception.code), str(error.exception))

    def test_existing_config_never_reports_zero_for_invalid_profile_or_key(self):
        f = self.fixture
        cfg = {"repository": str(f.repo), "checks": [["test"]], "profiles": {"one": {}}}
        self.assertIn("config_invalid", discovery.configuration_issues(cfg))
        cfg["profiles"]["one"] = {"engine": "omlx", "model": "model", "port": 8123,
                                  "start": ["omlx"], "opencode_model": "omlx/model", "key_env": "BAD_KEY"}
        with patch.dict(os.environ, {"BAD_KEY": "private\nheader"}):
            self.assertIn("credential_unavailable", discovery.configuration_issues(cfg))

    def test_cli_fallback_error_prints_a_single_runtime_support_prompt(self):
        result = subprocess.run([sys.executable, "-B", str(smoa.ROOT / "smoa.py"), "decode", "invalid"],
                                capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.count("SMoA diagnostic code:"), 1)
        self.assertEqual(result.stderr.count("BEGIN SMOA SUPPORT PROMPT"), 1)
        self.assertIn("- runtime_failure:", result.stderr)

    def test_strict_diagnosis_returns_failure_for_an_incomplete_candidate(self):
        f = self.fixture
        f.cfg.write_text('{"profiles": {}}')
        output = io.StringIO()
        with patch.object(sys, "argv", ["smoa.py", "diagnose", str(f.cfg), "--strict"]), \
                contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as error:
            smoa.main()
        self.assertEqual(error.exception.code, 1)
        self.assertIn("BEGIN SMOA SUPPORT PROMPT", output.getvalue())
        f.cfg.unlink()
        f.launch()
        with patch.object(sys, "argv", ["smoa.py", "diagnose", str(f.cfg), "--strict"]), \
                contextlib.redirect_stdout(output):
            self.assertEqual(smoa.main(), 0)


if __name__ == "__main__":
    unittest.main()
