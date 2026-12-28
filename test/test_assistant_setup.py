"""The agent handoff pauses before scanning or publishing active configuration."""
import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

import discovery
import installer
import smoa
import setup_scaffold
from test import test_consent


class AssistantSetupTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("ai_inventory.host", return_value={
            "platform": "macos", "architecture": "arm64", "runtime_supported": True,
            "runtime_verified": False}))
        self.fixture = test_consent.DiscoveryConsentTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_first_menu_writes_only_placeholder_scaffold_before_handoff(self):
        f = self.fixture
        before = set(f.home.rglob("*"))
        with patch.object(discovery, "discover", side_effect=AssertionError("Unexpected scan")):
            output = f.launch(answer="1\n")
        self.assertIn("1  Configure with your preferred assistant", f.stderr)
        self.assertIn("BEGIN SMOA SETUP PROMPT", output)
        self.assertIn(str(f.repo / "mac.json"), output)
        self.assertIn("Setup scaffold ready", output)
        f.assert_no_history()
        self.assertEqual(set(f.home.rglob("*")) - before, {f.repo / "mac.json", f.repo / "mac.discovery.json"})
        self.assertTrue(setup_scaffold.is_scaffold(f.repo / "mac.json"))

    def test_explicit_handoff_uses_requested_target_without_consuming_stdin(self):
        f = self.fixture
        target = f.home / "new configuration/mac.json"
        output = f.launch("--assistant-setup", "--out", target, answer="2\n", tty=False)
        self.assertEqual(f.consumed, 0)
        self.assertIn(str(target), output)
        self.assertTrue(setup_scaffold.is_scaffold(target))
        f.assert_no_history()

    def test_portable_assistant_handoff_needs_no_client_or_metal_scaffold(self):
        f = self.fixture
        target = f.home / "portable" / "mac.json"
        with patch("ai_inventory.host", return_value={"runtime_supported": False}), \
                patch("filegnos_inventory.Filegnos", side_effect=AssertionError):
            output = f.launch("--assistant-setup", "--out", target, tty=False)
        self.assertIn("filegnos-prepare", output)
        self.assertIn("smoa-index-setup-v1", output)
        self.assertNotIn("serve_argv", output)
        self.assertFalse(target.parent.exists())
        f.assert_no_history()

    def test_inventory_remains_json_and_does_not_offer_handoff(self):
        f = self.fixture
        result = json.loads(f.launch("--inventory-only", answer="3\n1\n"))
        self.assertNotIn("Configure with your preferred assistant", f.stderr)
        self.assertEqual(result["history_mode"], "excluded")
        with self.assertRaisesRegex(ValueError, "inventory-only"):
            f.launch("--assistant-setup", "--inventory-only", tty=False)
        f.assert_no_history()

    def test_history_permission_cannot_be_implicitly_combined_with_handoff(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.fixture.launch("--assistant-setup", "--with-history")
        self.assertEqual(error.exception.code, 2)
        self.fixture.assert_no_history()

    def test_installer_finishes_environment_and_scaffolds_before_handoff(self):
        f = self.fixture
        stream = io.StringIO("1\n")
        stream.isatty = lambda: True
        output = io.StringIO()
        with patch("sys.argv", ["smoa.py", "install"]), patch("sys.stdin", stream), \
                redirect_stdout(output), redirect_stderr(io.StringIO()), \
                patch.object(installer, "install_program") as install, \
                patch.object(discovery, "discover", side_effect=AssertionError("Unexpected scan")):
            smoa.main()
        self.assertIn(str(installer.config_path()), output.getvalue())
        self.assertTrue(setup_scaffold.is_scaffold(installer.config_path()))
        install.assert_called_once()
        f.assert_no_history()

    def test_explicit_installer_handoff_preserves_an_existing_profile(self):
        target = installer.config_path()
        target.parent.mkdir(parents=True)
        target.write_text('{"existing": true}')
        with patch("sys.argv", ["smoa.py", "install", "--assistant-setup"]), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                patch.object(installer, "install_program", side_effect=AssertionError("Unexpected install")), \
                self.assertRaisesRegex(ValueError, "already exists"):
            smoa.main()
        self.assertEqual(target.read_text(), '{"existing": true}')
        self.fixture.assert_no_history()

    def test_install_conflict_stops_before_scaffold_or_handoff(self):
        _, command = installer.locations()
        command.parent.mkdir(parents=True, exist_ok=True)
        command.write_text("another application")
        with patch("sys.argv", ["smoa.py", "install", "--assistant-setup"]), \
                patch.object(discovery, "choose_sources", side_effect=AssertionError), \
                self.assertRaises(installer.InstallConflict):
            smoa.main()
        self.assertFalse(installer.config_path().exists())
        self.assertEqual(command.read_text(), "another application")

    def test_handoff_reuses_only_an_existing_scaffold_without_overwriting(self):
        f = self.fixture
        f.launch(answer="\n")
        target = f.repo / "mac.json"
        before = target.read_bytes()
        output = f.launch("--assistant-setup", tty=False)
        self.assertIn("BEGIN SMOA SETUP PROMPT", output)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_setup_cli_rejects_scaffold_with_machine_readable_findings(self):
        f = self.fixture
        f.launch(answer="\n")
        config, report = f.repo / "mac.json", f.repo / "mac.discovery.json"
        target = f.home / "not-published.json"
        commands = [
            ["validate-setup", str(config), "--report", str(report), "--json"],
            ["publish-setup", str(config), "--report", str(report), "--out", str(target)],
        ]
        for command in commands:
            output = io.StringIO()
            with patch("sys.argv", ["smoa.py", *command]), redirect_stdout(output), \
                    self.assertRaises(SystemExit) as error:
                smoa.main()
            self.assertEqual(error.exception.code, 1)
            result = json.loads(output.getvalue())
            self.assertFalse(result["valid"])
            self.assertFalse(result["runtime_verified"])
            self.assertTrue(result["findings"])
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
