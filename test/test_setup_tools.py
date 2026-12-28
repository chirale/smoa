"""Setup publication revalidates local evidence and protects existing files."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import unittest

import setup_tools
import diagnostics
from test import test_discovery


class SetupToolsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.launch()
        self.target = self.fixture.home / "published/mac.json"
        self.details = self.target.with_name("mac.discovery.json")
        self.config_bytes = self.fixture.cfg.read_bytes()
        self.report_bytes = self.fixture.report.read_bytes()

    def publish(self, **kwargs):
        return setup_tools.publish(self.fixture.cfg, self.fixture.report, self.target, **kwargs)

    def cli(self, *arguments):
        parser = argparse.ArgumentParser()
        setup_tools.add_commands(parser.add_subparsers(dest="mode", required=True))
        args = parser.parse_args(list(map(str, arguments)))
        with contextlib.redirect_stdout(output := io.StringIO()):
            code = setup_tools.main(args)
        return code, output.getvalue()

    def test_deferred_auth_cli_publishes_pending_report_without_claiming_access(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        report = json.loads(self.report_bytes)
        report.update(configured=False, issues=["credential_unavailable", "omlx_affected"],
                      diagnostic_code=diagnostics.encode(["credential_unavailable", "omlx_affected"]),
                      auth_missing={"X_I2M": "Credential unavailable"})
        report["profiles"]["X_I2M"]["issues"] = ["credential_unavailable"]
        self.fixture.report.write_text(json.dumps(report))
        self.assertFalse(self.publish()["published"])
        arguments = (self.fixture.cfg, "--report", self.fixture.report, "--defer-auth")
        code, output = self.cli("validate-setup", *arguments, "--json")
        self.assertEqual(code, 0, output)
        self.assertTrue(json.loads(output)["deferred_auth"])
        code, output = self.cli("publish-setup", *arguments, "--out", self.target)
        result = json.loads(output)
        self.assertEqual(code, 0, output)
        self.assertTrue(result["published"])
        self.assertTrue(result["valid"])
        self.assertFalse(result["runtime_verified"])
        self.assertNotIn("PRIVATE_UNAVAILABLE_VARIABLE", output)
        self.assertEqual(json.loads(self.details.read_text()), report)
        self.assertEqual(self.target.read_bytes(), self.config_bytes)

    def test_replace_existing_handles_invalid_config_without_report(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"invalid prior configuration")
        setup_tools.backup(self.target)
        code, output = self.cli("publish-setup", self.fixture.cfg, "--report", self.fixture.report,
                                "--out", self.target, "--replace-existing")
        result = json.loads(output)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["published"])
        self.assertEqual(json.loads(self.target.read_text()), json.loads(self.config_bytes))
        self.assertEqual(json.loads(self.details.read_text()), json.loads(self.report_bytes))
        backup = Path(result["backups"]["configuration"])
        self.assertEqual(backup.name, "mac.json.1.bck")
        self.assertEqual(backup.read_bytes(), b"invalid prior configuration")
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
