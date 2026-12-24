"""The agent handoff pauses before scanning or publishing active configuration."""
import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

import discovery
import installer
import smoa
import test_consent


class AssistantSetupTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_consent.DiscoveryConsentTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_first_menu_can_handoff_without_scanning_or_writing_config(self):
        f = self.fixture
        before = set(f.home.rglob("*"))
        with patch.object(discovery, "discover", side_effect=AssertionError("Unexpected scan")):
            output = f.launch(answer="3\n")
        self.assertIn("3  Copy a setup prompt", f.stderr)
        self.assertIn("BEGIN SMOA SETUP PROMPT", output)
        self.assertIn(str(f.repo / "mac.json"), output)
        self.assertIn("Setup paused", output)
        f.assert_no_history()
        self.assertEqual(set(f.home.rglob("*")), before)

    def test_explicit_handoff_uses_requested_target_without_consuming_stdin(self):
        f = self.fixture
        target = f.home / "new configuration/mac.json"
        output = f.launch("--assistant-setup", "--out", target, answer="2\n", tty=False)
        self.assertEqual(f.consumed, 0)
        self.assertIn(str(target), output)
        self.assertFalse(target.parent.exists())
        f.assert_no_history()

    def test_inventory_remains_json_and_does_not_offer_handoff(self):
        f = self.fixture
        result = json.loads(f.launch("--inventory-only", answer="3\n1\n"))
        self.assertNotIn("3  Copy a setup prompt", f.stderr)
        self.assertEqual(result["history_mode"], "excluded")
        with self.assertRaisesRegex(ValueError, "inventory-only"):
            f.launch("--assistant-setup", "--inventory-only", tty=False)
        f.assert_no_history()

    def test_history_permission_cannot_be_implicitly_combined_with_handoff(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.fixture.launch("--assistant-setup", "--with-history")
        self.assertEqual(error.exception.code, 2)
        self.fixture.assert_no_history()

    def test_installer_handoff_targets_user_config_without_installing(self):
        f = self.fixture
        stream = io.StringIO("3\n")
        stream.isatty = lambda: True
        output = io.StringIO()
        with patch("sys.argv", ["smoa.py", "install"]), patch("sys.stdin", stream), \
                redirect_stdout(output), redirect_stderr(io.StringIO()), \
                patch.object(installer, "install_program", side_effect=AssertionError("Unexpected install")), \
                patch.object(discovery, "discover", side_effect=AssertionError("Unexpected scan")):
            smoa.main()
        self.assertIn(str(installer.config_path()), output.getvalue())
        self.assertFalse(installer.config_path().exists())
        f.assert_no_history()

    def test_explicit_installer_handoff_preserves_an_existing_profile(self):
        target = installer.config_path()
        target.parent.mkdir(parents=True)
        target.write_text('{"existing": true}')
        with patch("sys.argv", ["smoa.py", "install", "--assistant-setup"]), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), \
                patch.object(installer, "install_program", side_effect=AssertionError("Unexpected install")), \
                patch.object(installer, "check_existing", side_effect=AssertionError("Unexpected install check")):
            smoa.main()
        self.assertEqual(target.read_text(), '{"existing": true}')
        self.fixture.assert_no_history()


if __name__ == "__main__":
    unittest.main()
