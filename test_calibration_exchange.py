"""Portable references exclude local identity and require a complete matching setup."""
import copy
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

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
        self.report = {"protocol": 1, "state": "completed", "machine": self.machine,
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

    def save(self, payload=None, name="result.json"):
        payload = payload or exchange.build(self.cfg, self.report)
        (self.root / name).write_text(json.dumps(payload), encoding="utf-8")
        return payload

    def matching(self, cfg=None, machine=None, protocol=1):
        with patch("model_inventory.scan", return_value=[self.weight]):
            return exchange.find_match(cfg or self.cfg, machine or self.machine, self.root, protocol=protocol)

    def role_report(self):
        report = copy.deepcopy(self.report)
        report["protocol"] = 2
        row = report["profiles"][0]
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
        return report

    def test_export_is_private_subset_and_prompt_contains_complete_payload(self):
        result = exchange.export(self.cfg, self.role_report(), self.root)
        text = Path(result["report"]).read_text()
        prompt = Path(result["prompt"]).read_text()
        self.assertNotIn("PRIVATE", text + prompt)
        self.assertNotIn("/Users/", text + prompt)
        self.assertNotIn(str(self.root), prompt)
        payload = json.loads(text)
        self.assertTrue(result["eligible"])
        self.assertTrue(exchange.validate(payload))
        embedded = re.search(r"```json\n(.*?)\n```", prompt, re.S).group(1)
        self.assertEqual(json.loads(embedded), payload)
        self.assertIn(result["record_id"], prompt)
        self.assertIn("non indovinare", prompt)
        self.assertEqual(payload["record_id"], exchange._digest({k: v for k, v in payload.items() if k != "record_id"}))

    def test_exact_match_ignores_local_aliases_paths_and_hostname(self):
        payload = self.save()
        cfg = copy.deepcopy(self.cfg)
        profile = cfg["profiles"].pop("PRIVATE-ALIAS")
        cfg["profiles"]["different-local-alias"] = profile
        cfg["sequence"] = {key: "different-local-alias" for key in cfg["sequence"]}
        profile["model"] = "different-local-id"
        profile["start"][0] = "/different/bin/server"
        profile["start"][2] = "/different/weights.gguf"
        changed_machine = dict(self.machine, node="another-host")
        match = self.matching(cfg, changed_machine)
        self.assertEqual(match["record_id"], payload["record_id"])
        self.assertEqual(match["source"], "shared_reference")

    def test_offer_reuses_actual_portable_file_without_running_models(self):
        import calibration
        payload = self.save(exchange.build(self.cfg, self.role_report()))
        out = self.root / "local-run"
        out.mkdir()
        cfg = dict(self.cfg, calibration_catalog=str(self.root))
        supervisor = Mock()
        with patch("calibration.machine", return_value=self.machine), \
                patch("model_inventory.scan", return_value=[self.weight]), \
                patch("calibration.run", side_effect=AssertionError("Unexpected local benchmark")), \
                patch("builtins.input", side_effect=AssertionError("Unexpected prompt")):
            state = calibration.offer(cfg, self.root / "mac.json", out, supervisor, interactive=False)
        self.assertEqual(state["state"], "shared_reference")
        self.assertEqual(state["reference"]["record_id"], payload["record_id"])
        self.assertFalse(state["locally_measured"])
        self.assertFalse(supervisor.method_calls)
        self.assertEqual(json.loads((out / "calibration-reference.json").read_text()), state)

    def test_changed_hardware_or_execution_never_matches(self):
        self.save()
        for field, value in (("memory_bytes", 128 * 1024**3), ("gpu_cores", 32), ("cpu_cores", 12),
                             ("release", "25.3.0"), ("hardware_model", "Mac16,6")):
            with self.subTest(field=field):
                self.assertIsNone(self.matching(machine=dict(self.machine, **{field: value})))
        for field, value in (("model_revision", "b" * 40), ("engine_version", "1.2.4"),
                             ("opencode_version", "2.1.0"), ("context_tokens", 2048)):
            cfg = copy.deepcopy(self.cfg)
            cfg["profiles"]["PRIVATE-ALIAS"][field] = value
            with self.subTest(field=field):
                self.assertIsNone(self.matching(cfg))
        cfg = copy.deepcopy(self.cfg)
        cfg["calibration"] = {"agent_timeout": 30}
        self.assertIsNone(self.matching(cfg))

    def test_unknown_identity_or_tuning_exports_but_is_ineligible(self):
        for field in ("engine_version", "model_repository", "model_revision", "opencode_version"):
            cfg = copy.deepcopy(self.cfg)
            del cfg["profiles"]["PRIVATE-ALIAS"][field]
            payload = exchange.build(cfg, self.report)
            self.assertFalse(payload["reuse_eligible"])
            self.assertIsNone(payload["signature"])
            self.assertTrue(exchange.validate(payload))
        cfg = copy.deepcopy(self.cfg)
        cfg["profiles"]["PRIVATE-ALIAS"]["start"].extend(["--custom-secret", "PRIVATE-SECRET"])
        payload = exchange.build(cfg, self.report)
        self.assertFalse(payload["reuse_eligible"])
        self.assertNotIn("PRIVATE", json.dumps(payload))
        self.assertFalse(exchange.build(self.cfg, dict(self.report, machine={}))['reuse_eligible'])

    def test_apple_silicon_legacy_model_identifiers_are_supported(self):
        for model in ("MacBookAir10,1", "MacBookPro18,1", "Macmini9,1", "iMac21,1"):
            with self.subTest(model=model):
                payload = exchange.build(self.cfg, dict(self.report, machine=dict(self.machine, hardware_model=model)))
                self.assertTrue(payload["reuse_eligible"])
                self.assertTrue(exchange.validate(payload))

    def test_absent_or_empty_catalog_does_not_scan_weights(self):
        with patch("model_inventory.scan", side_effect=AssertionError("Unexpected weights scan")):
            self.assertIsNone(exchange.find_match(self.cfg, self.machine, self.root))
            self.assertIsNone(exchange.find_match(self.cfg, self.machine, self.root / "absent"))

    def test_malicious_public_fields_are_not_exported(self):
        cfg = copy.deepcopy(self.cfg)
        profile = cfg["profiles"]["PRIVATE-ALIAS"]
        profile.update(model_repository="/Users/PRIVATE/model", engine_version="SECRET token",
                       opencode_version="https://PRIVATE/", model_revision="PRIVATE-branch")
        report = copy.deepcopy(self.report)
        report["machine"].update(processor="PRIVATE-PROCESSOR", hardware_model="/PRIVATE/path")
        report["profiles"][0]["coding"]["seconds"] = float("nan")
        payload = exchange.build(cfg, report)
        text = json.dumps(payload, allow_nan=False)
        self.assertNotIn("PRIVATE", text)
        self.assertNotIn("SECRET", text)
        self.assertFalse(payload["reuse_eligible"])

    def test_failed_or_nonmetal_measurements_are_not_reused(self):
        for change in ("failed", "metal", "checks"):
            report = copy.deepcopy(self.report)
            row = report["profiles"][0]
            if change == "failed":
                row["state"] = "failed"
            elif change == "metal":
                row["metal"]["verified"] = False
            else:
                row["coding"]["checks_completed"] = False
            self.save(exchange.build(self.cfg, report))
            self.assertIsNone(self.matching())

    def test_digest_errors_and_unknown_fields_are_rejected(self):
        original = self.save()
        original["measurements"][0]["total_seconds"] = 999
        self.save(original)
        self.assertIsNone(self.matching())
        original = exchange.build(self.cfg, self.report)
        original["unsafe_field"] = "PRIVATE"
        original["record_id"] = exchange._digest({k: v for k, v in original.items() if k != "record_id"})
        self.save(original)
        self.assertIsNone(self.matching())
        original = exchange.build(self.cfg, self.report)
        original["match"]["profiles"][0]["private_path"] = "PRIVATE"
        original["record_id"] = exchange._digest({k: v for k, v in original.items() if k != "record_id"})
        self.assertFalse(exchange.validate(original))

    def test_repeated_successful_measurements_use_deterministic_record(self):
        self.save(exchange.build(self.cfg, self.report))
        other = copy.deepcopy(self.report)
        other["profiles"][0]["total_seconds"] = 9.0
        second = self.save(exchange.build(self.cfg, other), "other.json")
        expected = min(exchange.build(self.cfg, self.report)["record_id"], second["record_id"])
        matched = self.matching()
        self.assertEqual(matched["record_id"], expected)
        self.assertEqual(matched["matching_records"], 2)

    def test_functional_contradiction_prevents_reuse(self):
        self.save()
        other = copy.deepcopy(self.report)
        other["profiles"][0]["coding"]["passed"] = False
        other["profiles"][0]["state"] = "failed"
        failed = exchange.build(self.cfg, other)
        self.assertTrue(exchange.validate(failed))
        self.assertIsNotNone(failed["signature"])
        self.save(failed, "failed.json")
        self.assertIsNone(self.matching())

    def test_bounded_input_and_no_symlink_following(self):
        (self.root / "large.json").write_bytes(b" " * (exchange.MAX_BYTES + 1))
        (self.root / "bad.json").write_text('{"value": NaN}')
        self.assertIsNone(self.matching())
        target = self.root / "valid.txt"
        target.write_text(json.dumps(exchange.build(self.cfg, self.report)))
        try:
            (self.root / "link.json").symlink_to(target)
        except OSError:
            return
        self.assertIsNone(self.matching())

    def test_role_evidence_roundtrips_with_local_only_alias_bindings(self):
        payload = self.save(exchange.build(self.cfg, self.role_report()))
        self.assertTrue(exchange.validate(payload))
        self.assertTrue(payload["reuse_eligible"])
        matched = self.matching(protocol=2)
        measurements = matched["measurements"]
        self.assertEqual(measurements, payload["measurements"])
        self.assertEqual(matched["profile_map"]["PRIVATE-ALIAS"], measurements[0]["profile"])
        self.assertEqual(matched["profile_descriptions"]["PRIVATE-ALIAS"], payload["match"]["profiles"][0])
        self.assertEqual(measurements[0]["roles"]["review"]["seconds"], 1.3)
        self.assertTrue(measurements[0]["roles"]["make"]["checks"]["head_unchanged"])
        self.assertNotIn("PRIVATE", json.dumps(payload))
        self.assertIsNone(self.matching(protocol=1))

    def test_unassigned_candidates_are_exported_and_required_for_a_match(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["profiles"]["PRIVATE-CANDIDATE"] = copy.deepcopy(cfg["profiles"]["PRIVATE-ALIAS"])
        cfg["profiles"]["PRIVATE-CANDIDATE"]["model_revision"] = "b" * 40
        report = self.role_report()
        candidate = copy.deepcopy(report["profiles"][0])
        candidate["alias"] = "PRIVATE-CANDIDATE"
        report["profiles"].append(candidate)
        payload = self.save(exchange.build(cfg, report))
        self.assertTrue(exchange.validate(payload))
        self.assertTrue(payload["reuse_eligible"])
        self.assertEqual(len(payload["measurements"]), 2)
        self.assertEqual(set(self.matching(cfg, protocol=2)["profile_map"]), set(cfg["profiles"]))
        self.assertIsNone(self.matching(protocol=2))

    def test_missing_failed_or_untimed_roles_prevent_reuse_without_exposing_errors(self):
        self.save(exchange.build(self.cfg, self.role_report()), "passed.json")
        for replacement in (None, {"passed": False, "error_type": "PRIVATE-ERROR"},
                            {"passed": True, "seconds": float("inf"), "checks": {}},
                            {"passed": True, "seconds": 1, "checks": {"structured_response": True}}):
            with self.subTest(replacement=replacement):
                report = self.role_report()
                report["profiles"][0]["roles"]["review"] = replacement
                payload = self.save(exchange.build(self.cfg, report), "failed.json")
                self.assertTrue(exchange.validate(payload))
                self.assertFalse(payload["reuse_eligible"])
                self.assertIsNotNone(payload["signature"])
                self.assertNotIn("PRIVATE", json.dumps(payload, allow_nan=False))
                self.assertIsNone(self.matching(protocol=2))

    def test_role_public_schema_rejects_unknown_nested_fields_and_unbounded_metrics(self):
        report = self.role_report()
        probe = report["profiles"][0]["roles"]["review"]
        probe.update(scope="PRIVATE-SCOPE", timing_scope="PRIVATE-TIMING", prompt="PRIVATE-PROMPT")
        probe["checks"]["PRIVATE-CHECK"] = True
        clean = exchange.build(self.cfg, report)
        self.assertTrue(exchange.validate(clean))
        self.assertNotIn("PRIVATE", json.dumps(clean))
        for mutate in (
                lambda role: role.update(scope="PRIVATE-SCOPE"),
                lambda role: role.update(extra="PRIVATE"),
                lambda role: role["checks"].update(unknown=True),
                lambda role: role["checks"].update(structured_response=1),
                lambda role: role.update(seconds=-1),
                lambda role: role.update(seconds=10**13)):
            payload = copy.deepcopy(clean)
            mutate(payload["measurements"][0]["roles"]["review"])
            payload["record_id"] = exchange._digest({k: v for k, v in payload.items() if k != "record_id"})
            self.assertFalse(exchange.validate(payload))

    def test_protocol_one_and_unknown_protocol_do_not_supply_role_evidence(self):
        self.save()
        self.assertIsNone(self.matching(protocol=2))
        report = self.role_report()
        report["protocol"] = 3
        payload = exchange.build(self.cfg, report)
        self.assertTrue(exchange.validate(payload))
        self.assertFalse(payload["reuse_eligible"])
        self.assertIsNone(payload["signature"])


if __name__ == "__main__":
    unittest.main()
