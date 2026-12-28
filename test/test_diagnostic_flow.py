"""Diagnose an incomplete setup and decode its number away from the original files."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import diagnostics


class DiagnosticFlowTest(unittest.TestCase):
    def test_diagnose_and_decode_without_sharing_the_configuration(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        config = home / "mac.json"
        config.write_text(json.dumps({"profiles": {
            "one": {"engine": "omlx", "model": "CHANGE_PRIVATE_NAME", "key_env": "OMLX_API_KEY"}},
            "repository": "CHANGE_REPOSITORY", "checks": []}))
        command = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "smoa.py")]
        env = {"HOME": str(home), "PATH": ""}
        result = subprocess.run([*command, "diagnose", config, "--strict"], cwd=home, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1, result.stderr)
        code = result.stdout.split("smoa decode ")[-1].strip()
        self.assertTrue(code.isdecimal(), result.stdout)
        config.unlink()
        decoded = subprocess.check_output([*command, "decode", code], cwd=home, env=env, text=True, timeout=10)
        for issue in ("placeholders", "env_missing", "repository_missing", "checks_missing", "omlx_affected"):
            self.assertIn(diagnostics.ACTIONS[issue], decoded)
        for private in ("PRIVATE_NAME", "OMLX_API_KEY", str(home)):
            self.assertNotIn(private, result.stdout + result.stderr + decoded)
