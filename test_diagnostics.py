"""Pure diagnostic codec checks: no configurations, services, or credentials."""
import argparse
import contextlib
import io
import unittest

import diagnostics


class DiagnosticsTest(unittest.TestCase):
    def test_stable_bit_assignments(self):
        names = (
            "repository_missing", "checks_missing", "opencode_missing", "unsloth_missing",
            "omlx_missing", "dwarfstar_missing", "weights_missing", "weights_ambiguous",
            "route_missing", "route_ambiguous", "pair_unconfirmed", "env_missing",
            "credential_unavailable", "history_missing", "history_unrecognized", "placeholders",
            "config_missing", "config_invalid", "unsupported_host", "port_in_use",
            "runtime_failure", "calibration_failed", "unsloth_affected", "omlx_affected",
            "dwarfstar_affected",
        )
        self.assertEqual(diagnostics.VERSION, 1)
        self.assertEqual(diagnostics.BASE, 1_000_000_000)
        self.assertEqual(diagnostics.FLAGS, {name: 1 << bit for bit, name in enumerate(names)})
        for name, flag in diagnostics.FLAGS.items():
            self.assertEqual(diagnostics.encode([name]), 1_000_000_000 + flag)
            self.assertEqual(diagnostics.decode(1_000_000_000 + flag), [name])

    def test_empty_and_all_flags_roundtrip(self):
        self.assertEqual(diagnostics.encode([]), 0)
        self.assertEqual(diagnostics.decode(0), [])
        self.assertEqual(diagnostics.decode("0"), [])
        combined = diagnostics.encode(diagnostics.FLAGS)
        self.assertEqual(combined, 1_033_554_431)
        self.assertEqual(diagnostics.decode(combined), list(diagnostics.FLAGS))

    def test_combination_is_reversible_order_independent_and_deduplicated(self):
        issues = ["weights_ambiguous", "credential_unavailable", "omlx_affected"]
        expected = 1_000_000_000 + 128 + 4096 + 8_388_608
        self.assertEqual(diagnostics.encode(issues), expected)
        self.assertEqual(diagnostics.encode(reversed(issues)), expected)
        self.assertEqual(diagnostics.encode(issues + issues), expected)
        self.assertEqual(diagnostics.decode(str(expected)), issues)

    def test_unknown_issue_does_not_echo_input(self):
        for issues in (["private-path-or-value"], [["nested"]], [None], None, "weights_missing"):
            with self.subTest(issues=issues), self.assertRaises(ValueError) as error:
                diagnostics.encode(issues)
            self.assertNotIn("private-path-or-value", str(error.exception))

    def test_unknown_versions_bits_and_empty_envelope_are_rejected(self):
        for code in (1, 999_999_999, 1_000_000_000, 1_033_554_432, 1_067_108_865,
                     2_000_000_001, 10_000_000_001):
            with self.subTest(code=code), self.assertRaises(ValueError):
                diagnostics.decode(code)

    def test_invalid_formats_are_rejected(self):
        for code in (True, False, None, 1.0, -1, "", " 1000000001", "1000000001\n",
                     "+1000000001", "-1", "01000000001", "1_000_000_001", "1e9",
                     "1000000001.0", "100000000000", "١٠٠٠٠٠٠٠٠١"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                diagnostics.decode(code)

    def test_diagnostic_error_has_canonical_issues_and_shareable_number(self):
        error = diagnostics.DiagnosticError("Setup is incomplete", ["env_missing", "weights_missing", "env_missing"])
        self.assertIsInstance(error, ValueError)
        self.assertEqual(error.issues, ("weights_missing", "env_missing"))
        self.assertEqual(error.code, 1_000_002_112)
        self.assertIn("Setup is incomplete", str(error))
        self.assertIn("SMoA diagnostic code: 1000002112", str(error))

    def test_cli_decodes_without_local_data(self):
        parser = argparse.ArgumentParser()
        diagnostics.add_command(parser.add_subparsers(dest="mode", required=True))
        args = parser.parse_args(["decode", "1000000128"])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            diagnostics.main(args)
        self.assertIn("SMoA diagnostic code: 1000000128", output.getvalue())
        self.assertIn(diagnostics.DESCRIPTIONS["weights_ambiguous"], output.getvalue())
        self.assertIn(diagnostics.ACTIONS["weights_ambiguous"], output.getvalue())
        with contextlib.redirect_stdout(output := io.StringIO()):
            diagnostics.main(parser.parse_args(["decode", "0"]))
        self.assertIn("No issues were detected", output.getvalue())

    def test_runtime_diagnostic_keeps_runtime_error_type_and_metadata(self):
        error = diagnostics.DiagnosticRuntimeError("Port occupied", ["port_in_use", "port_in_use"])
        self.assertIsInstance(error, RuntimeError)
        self.assertNotIsInstance(error, ValueError)
        self.assertEqual(error.issues, ("port_in_use",))
        self.assertEqual(error.code, 1_000_524_288)
        self.assertEqual(str(error), "Port occupied\n" + diagnostics.format_report(error.issues))


if __name__ == "__main__":
    unittest.main()
