"""System cards render one evidence snapshot without rescans or raw secrets."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import system_card


class SystemCardTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {
            "repository": "/projects/example", "checks": [["python3", "-B", "-m", "unittest", "-v"]],
            "sequence": {"I1": "primary", "P1": "primary"},
            "profiles": {"primary": {"engine": "dwarfstar", "model": "served-model", "port": 8100,
                "opencode_model": "dwarfstar/served-model", "opencode_bin": "/bin/opencode",
                "start": ["/bin/ds4-server", "--ctx", "8192"],
                "opencode_auth": {"apiKey": "never-copy-secret"}}},
        }
        self.old = {"path": "/weights/model.gguf", "name": "disk-model", "format": "gguf",
                    "bytes": 1024 ** 3, "complete": True,
                    "metadata": {"status": "ok", "source": "/weights/model.gguf",
                                 "architecture": "old-architecture", "quantization": {"label": "old-label"}}}
        self.report = {"profiles": {"primary": {"selected": "/weights/model.gguf"}},
                       "models": [self.old], "history": "never-copy-history"}
        self.current = copy.deepcopy(self.old)
        self.current.update(bytes=2 * 1024 ** 3)
        self.current["metadata"].update(architecture="fresh-architecture", status="partial",
                                       quantization={"file_type": 32, "version": 2})
        self.validation = {"valid": True, "diagnostic_code": 0, "findings": [], "warnings": [],
            "evidence": {"checked_at": "2026-01-02T03:04:05+00:00", "profiles": {"1": {
                "weights_checked": True, "weights": self.current,
                "executable": {"available": True, "requires_mount": False}, "route_available": True}}}}
        self.hardware = {"system": "Darwin", "release": "test", "machine": "arm64",
                         "hardware_model": "Mac-test", "processor": "Apple test chip",
                         "memory_bytes": 32 * 1024 ** 3, "cpu_cores": 10, "gpu_cores": 16,
                         "serial": "never-copy-serial"}

    def snapshot(self):
        return system_card.build_snapshot(self.cfg, self.report, self.validation,
            config_path=Path("/config/mac.json"), report_path=Path("/config/mac.discovery.json"),
            hardware=self.hardware)

    def test_prefers_fresh_metadata_and_preserves_input_objects(self):
        before = copy.deepcopy((self.cfg, self.report, self.validation, self.hardware))
        card = self.snapshot()
        profile = card["profiles"][0]
        self.assertEqual(card["schema"], "smoa-system-card-v1")
        self.assertEqual(card["captured_at"], self.validation["evidence"]["checked_at"])
        self.assertEqual(card["hardware"]["architecture"], "arm64")
        self.assertEqual(profile["weights"]["architecture"], "fresh-architecture")
        self.assertEqual(profile["weights"]["bytes"], 2 * 1024 ** 3)
        self.assertEqual(profile["weights"]["source"], "current_validation")
        self.assertEqual(profile["weights"]["metadata_status"], "partial")
        self.assertEqual(profile["weights"]["quantization_label"], "file_type 32; version 2")
        self.assertEqual(profile["context_tokens"], 8192)
        self.assertEqual(profile["roles"], {"state": "saved", "assignments": ["I1", "P1"]})
        self.assertFalse(profile["runtime_verified"])
        self.assertEqual(card["project"]["checks"][0]["status"], "configured_not_run")
        self.assertEqual(before, (self.cfg, self.report, self.validation, self.hardware))

    def test_missing_current_weights_never_reuse_stale_completeness_or_metadata(self):
        self.validation["valid"] = False
        self.validation["findings"] = [{"profile": 1, "issue": "weights_missing", "field": "profiles.weights",
                                        "action": "Select complete weights."}]
        self.validation["evidence"]["profiles"]["1"]["weights"] = None
        card = self.snapshot()
        weight = card["profiles"][0]["weights"]
        self.assertEqual(card["status"]["state"], "needs_attention")
        self.assertEqual(card["profiles"][0]["state"], "blocked")
        self.assertFalse(weight["complete"])
        self.assertIsNone(weight["architecture"])
        self.assertIsNone(weight["bytes"])
        self.assertEqual(weight["path"], "/weights/model.gguf")
        self.validation["evidence"]["profiles"]["1"]["weights_checked"] = False
        unverified = self.snapshot()["profiles"][0]["weights"]
        self.assertIsNone(unverified["complete"])
        self.assertIsNone(unverified["architecture"])

    def test_partial_profile_errors_and_mount_causes_are_preserved(self):
        self.validation["valid"] = False
        self.validation["evidence"]["profiles"]["1"]["executable"] = {
            "available": False, "requires_mount": True, "reason": "missing_mount_target",
            "target_path": "/Volumes/oMLX/omlx-cli", "mount_point": "/Volumes/oMLX"}
        self.validation["findings"] = [{"profile": 1, "issue": "omlx_missing", "field": "profiles.start",
                                        "action": "Select an available CLI."}]
        self.validation["warnings"] = [{"profile": 1, "message": "Requires mounted volume."}]
        profile = self.snapshot()["profiles"][0]
        self.assertEqual(profile["status_label"], "CLI unavailable")
        self.assertEqual(profile["warnings"], ["Requires mounted volume."])
        self.assertEqual(profile["executable"]["mount_point"], "/Volumes/oMLX")

    def test_stored_weights_and_unknown_quantization_have_explicit_provenance(self):
        self.validation.pop("evidence")
        self.old["metadata"].update(status="partial", architecture=None, quantization={"version": 2})
        card = self.snapshot()
        weights = card["profiles"][0]["weights"]
        self.assertEqual(weights["source"], "saved_report")
        self.assertEqual(weights["quantization_label"], "not determined; version 2")
        self.assertIsNone(weights["architecture"])
        self.assertIn("unknown metadata alone does not invalidate weights", system_card.render_terminal(card))
        self.old["metadata"]["quantization"] = {"bits": 8, "method": "affine", "group_size": 64}
        self.assertEqual(self.snapshot()["profiles"][0]["weights"]["quantization_label"], "8-bit; affine; group size 64")

    def test_inventory_preserves_auxiliary_named_entries_without_inferred_roles(self):
        self.report["models"].append({"path": "/weights/drafter", "name": "drafter", "format": "safetensors",
                                     "complete": True, "metadata": {}})
        card = self.snapshot()
        self.assertEqual(card["totals"], {"profiles": 1, "ready_profiles": 1, "inventory_items": 2, "unselected_items": 1})
        self.assertEqual(card["inventory"][0]["name"], "drafter")
        self.assertNotIn("roles", card["inventory"][0])
        compact = system_card.render_terminal(card)
        inventory = system_card.render_terminal(card, inventory=True)
        self.assertNotIn("drafter", compact)
        self.assertIn("drafter", inventory)
        self.assertIn("not freshly verified", inventory)

    def test_redacts_credentials_inline_programs_url_secrets_and_control_characters(self):
        self.cfg["checks"] = [["checker", "--token", "secret-token", "--password=secret-pass",
                               "https://user:secret-user@localhost:8100/v1?api_key=secret-query#secret-fragment",
                               "TOKEN=secret-env", "--header", "Authorization: secret-header"],
                              ["python3", "-c", "print('secret-program')"]]
        self.cfg["profiles"]["primary"]["model"] = "model\x1b[2J\r\u202espoofed"
        self.hardware["processor"] = "chip\x00\x07"
        card = self.snapshot()
        payload = json.dumps(card, ensure_ascii=False)
        for secret in ("secret-token", "secret-pass", "secret-user", "secret-query", "secret-fragment", "secret-env",
                       "secret-header", "secret-program", "never-copy-secret", "never-copy-history", "never-copy-serial"):
            self.assertNotIn(secret, payload)
        for control in ("\x1b", "\r", "\u202e", "\x00", "\x07"):
            self.assertNotIn(control, system_card.render_terminal(card, details=True))
        self.assertIn("https://localhost:8100/v1", payload)
        self.assertIn("[redacted]", payload)

    def test_snapshot_and_rendering_do_not_read_files_or_collect_hardware(self):
        with patch("builtins.open", side_effect=AssertionError("Unexpected read")), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected process")), \
                patch("pathlib.Path.stat", side_effect=AssertionError("Unexpected stat")), \
                patch("calibration.machine", side_effect=AssertionError("Unexpected hardware read")):
            card = self.snapshot()
            first = system_card.render_terminal(card)
            self.assertEqual(first, system_card.render_terminal(card))

    def test_unknown_mount_dependency_stays_unknown_without_evidence(self):
        self.validation.pop("evidence")
        profile = self.snapshot()["profiles"][0]
        self.assertIsNone(profile["executable"]["requires_mount"])
        self.assertIsNone(profile["executable"]["available"])

    def test_oversized_and_nonfinite_numbers_do_not_escape_or_break_rendering(self):
        huge = 10 ** 400
        self.hardware.update(memory_bytes=huge, cpu_cores=huge, gpu_cores=huge)
        self.cfg["profiles"]["primary"].update(context_tokens=huge, start=["/bin/server"])
        self.current["bytes"] = huge
        self.current["metadata"]["quantization"] = {"bits": huge, "file_type": huge}
        card = self.snapshot()
        self.assertIsNone(card["hardware"]["memory_bytes"])
        self.assertIsNone(card["hardware"]["cpu_cores"])
        self.assertIsNone(card["profiles"][0]["context_tokens"])
        self.assertIsNone(card["profiles"][0]["weights"]["bytes"])
        self.assertIsNone(card["profiles"][0]["weights"]["quantization_label"])
        system_card.render_terminal(card)
        for value in (huge, float("nan"), float("inf"), -float("inf"), -1, True):
            self.assertEqual(system_card._size(value), "not reported")

    def test_terminal_width_details_and_precise_labels(self):
        self.cfg["profiles"]["primary"]["model"] = "Large-model-" + "非常大" * 15
        card = self.snapshot()
        output = system_card.render_terminal(card, width=32)
        self.assertTrue(all(system_card._columns(line) <= 32 for line in output.splitlines()))
        normal = system_card.render_terminal(card)
        detail = system_card.render_terminal(card, details=True)
        self.assertNotIn("/weights/model.gguf", normal)
        self.assertNotIn("/bin/ds4-server", normal)
        self.assertIn("/weights/model.gguf", detail)
        self.assertIn("/bin/ds4-server", detail)
        self.assertIn("Weights on disk", normal)
        self.assertIn("Configured context", normal)
        self.assertIn("CPU architecture", normal)
        self.assertIn("Model architecture", normal)
        self.assertIn("saved assignments", normal)

    def test_absent_and_malformed_inputs_render_without_fabricated_readiness(self):
        for cfg, report in ((None, None), ({"profiles": []}, []),
                            ({"profiles": {"bad": 5, "other": {"engine": [], "start": 1}}},
                             {"models": [None, {"path": [], "metadata": {"status": []}}]})):
            with self.subTest(cfg=cfg):
                card = system_card.build_snapshot(cfg, report, {"valid": False, "findings": [None]},
                    config_path="config.json", report_path="report.json", hardware={}, captured_at="fixed")
                output = system_card.render_terminal(card, details=True, inventory=True)
                self.assertFalse(card["status"]["valid"])
                self.assertNotIn("Static validation passed", output)
                self.assertEqual(card["captured_at"], "fixed")
                self.assertIsNone(card["hardware"]["memory_bytes"])


if __name__ == "__main__":
    unittest.main()
