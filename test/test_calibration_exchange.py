"""Portable references exclude local identity and require a complete matching setup."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import calibration_exchange as exchange


class ExchangeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.machine = {"system": "Darwin", "release": "25.2.0", "machine": "arm64",
                        "processor": "Apple M4 Max", "hardware_model": "Mac16,5",
                        "memory_bytes": 64 * 1024**3, "cpu_cores": 16, "gpu_cores": 40,
                        "node": "PRIVATE-HOSTNAME"}
        self.weight = {"path": "/Users/PRIVATE/weights/model.gguf", "name": "PRIVATE-MODEL",
                       "format": "gguf", "bytes": 123456, "complete": True,
                       "metadata": {"status": "ok", "source": "/PRIVATE/config.json",
                                    "architecture": "PRIVATE-ARCH",
                                    "quantization": {"file_type": 15, "version": 2, "label": "PRIVATE-LABEL"}}}
        profile = {"engine": "dwarfstar", "model": "PRIVATE-LOCAL-ID", "backend": "metal",
                   "start": ["/Users/PRIVATE/bin/server", "-m", "/Users/PRIVATE/model.gguf",
                             "--ctx", "4096", "--host", "127.0.0.1", "--port", "8100"],
                   "engine_version": "1.2.3", "opencode_version": "2.0.1",
                   "model_repository": "public-author/public-model", "model_revision": "a" * 40,
                   "opencode_model": "private-provider/PRIVATE-LOCAL-ID", "key_env": "PRIVATE_API_KEY"}
        self.cfg = {"sequence": {"I1": "PRIVATE-ALIAS", "M1": "PRIVATE-ALIAS"},
                    "profiles": {"PRIVATE-ALIAS": profile}}
        self.report = {"protocol": 2, "state": "completed", "machine": self.machine,
                       "profiles": [{"alias": "PRIVATE-ALIAS", "engine": "dwarfstar",
                                     "model": "PRIVATE-LOCAL-ID", "weights": [self.weight],
                                     "state": "passed", "metal": {"backend": "metal", "verified": True},
                                     "startup_and_load_seconds": 4.1, "total_seconds": 8.0,
                                     "json": {"passed": True, "seconds": 1.0, "completion_tokens": 8,
                                              "output_tokens_per_second": 8.0, "prompt": "PRIVATE-PROMPT"},
                                     "coding": {"passed": True, "seconds": 2.0, "checks_completed": True,
                                                "checks_read_only": True, "file_edit_observed": True,
                                                "only_expected_file_changed": True, "head_unchanged": True},
                                     "live_models": [{"id": "PRIVATE-LISTED-MODEL"}]}]}

        row = self.report["profiles"][0]
        row["roles"] = {
            "investigation": {"passed": True, "seconds": 1.1, "checks": {
                "structured_response": True, "correct_location": True,
                "boundary_counterexample": True, "observed_results": True}},
            "plan": {"passed": True, "seconds": 1.2, "checks": {
                "structured_response": True, "minimal_edit": True, "acceptance_cases": True}},
            "review": {"passed": True, "seconds": 1.3, "checks": {
                "structured_response": True, "rejects_incomplete_fix": True,
                "counterexample_reproduces": True, "observed_results": True}},
            "make": dict(row["coding"]),
        }

    def test_role_evidence_roundtrips_with_local_only_alias_bindings(self):
        shared = exchange.export(self.cfg, self.report, self.root)
        payload = json.loads(Path(shared["report"]).read_text())
        self.assertTrue(exchange.validate(payload))
        self.assertTrue(payload["reuse_eligible"])
        with patch("model_inventory.scan", return_value=[self.weight]):
            matched = exchange.find_match(self.cfg, self.machine, self.root, protocol=2)
        measurements = matched["measurements"]
        self.assertEqual(measurements, payload["measurements"])
        self.assertEqual(matched["profile_map"]["PRIVATE-ALIAS"], measurements[0]["profile"])
        self.assertEqual(matched["profile_descriptions"]["PRIVATE-ALIAS"], payload["match"]["profiles"][0])
        self.assertEqual(measurements[0]["roles"]["review"]["seconds"], 1.3)
        self.assertTrue(measurements[0]["roles"]["make"]["checks"]["head_unchanged"])
        self.assertNotIn("PRIVATE", json.dumps(payload))
