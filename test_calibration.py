"""Consent, invalidation, bounded probes, and failures without real models."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import subprocess
import unittest
from fixtures.filegnos import fake_filegnos
from unittest.mock import Mock, patch

import calibration


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(fake_filegnos())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "mac.json"
        self.out = self.root / "out"
        self.out.mkdir()
        self.cfg = {"sequence": {"I1": "one", "M1": "one"}, "profiles": {"one": {
            "engine": "dwarfstar", "model": "tiny", "start": ["missing-test-binary"], "backend": "metal"}}}
        self.supervisor = Mock()

    def test_noninteractive_first_run_never_implies_consent(self):
        state = calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False)
        self.assertEqual(state["state"], "not_requested")
        self.assertFalse(calibration.state_path(self.config).exists())
        self.supervisor.assert_not_called()
        with self.assertRaisesRegex(ValueError, "--yes"):
            calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False, force=True)

    @patch("builtins.input", return_value="")
    def test_defer_is_saved_and_does_not_repeat_prompt(self, ask):
        calibration.offer(self.cfg, self.config, self.out, self.supervisor)
        result = calibration.offer(self.cfg, self.config, self.out, self.supervisor)
        self.assertEqual(result["state"], "later")
        self.assertEqual(ask.call_count, 1)
        self.assertFalse(self.supervisor.method_calls)

    @patch("calibration.metal.require_host")
    @patch("calibration.run", return_value={"profiles": [{"state": "passed"}]})
    def test_yes_caches_result_and_force_needs_fresh_consent(self, run, host):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            result = calibration.offer(self.cfg, self.config, self.out, self.supervisor, decision="yes", interactive=False)
        self.assertEqual(result["passed"], 1)
        public = Path(result["share_report"]).read_text(encoding="utf-8")
        prompt = Path(result["github_prompt"]).read_text(encoding="utf-8")
        self.assertIn(public, prompt)
        self.assertIn(prompt, output.getvalue())
        calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False)
        self.assertEqual(run.call_count, 1)
        with self.assertRaises(ValueError):
            calibration.offer(self.cfg, self.config, self.out, self.supervisor, force=True, interactive=False)

    def test_profile_and_weights_changes_invalidate(self):
        model = self.root / "weights.gguf"
        model.write_bytes(b"first")
        self.cfg["profiles"]["one"]["model_path"] = str(model)
        first = calibration.identity(self.cfg)
        model.write_bytes(b"second variant")
        self.assertNotEqual(first, calibration.identity(self.cfg))
        second = calibration.identity(self.cfg)
        self.cfg["profiles"]["one"]["context_tokens"] = 4096
        self.assertNotEqual(second, calibration.identity(self.cfg))

    def test_sibling_shard_and_opencode_upgrade_invalidate(self):
        first = self.root / "model-00001-of-00002.gguf"
        second = self.root / "model-00002-of-00002.gguf"
        client = self.root / "client"
        for path in (first, second, client):
            path.write_bytes(b"first version")
        self.cfg["profiles"]["one"].update(start=["missing", "-m", str(first)], opencode_bin=str(client))
        initial = calibration.identity(self.cfg)
        second.write_bytes(b"new shard data")
        self.assertNotEqual(initial, calibration.identity(self.cfg))
        before_client = calibration.identity(self.cfg)
        client.write_bytes(b"new client version")
        self.assertNotEqual(before_client, calibration.identity(self.cfg))

    @patch("calibration.platform.system", return_value="Darwin")
    @patch("calibration.subprocess.check_output")
    def test_machine_records_actual_chip_and_memory(self, command, system):
        gpu = {"sppci_bus": "spdisplays_builtin", "sppci_device_type": "spdisplays_gpu",
               "spdisplays_vendor": "sppci_vendor_Apple", "sppci_model": "Apple M4 Max", "sppci_cores": "40",
               "spdisplays_ndrvs": [{"_spdisplays_display-serial-number": "private"}]}
        command.side_effect = [b"Mac16,11\n68719476736\nApple M4 Max\n16\n",
                               json.dumps({"SPDisplaysDataType": [gpu]}).encode()]
        hardware = calibration.machine()
        self.assertEqual(hardware["processor"], "Apple M4 Max")
        self.assertEqual(hardware["memory_bytes"], 68719476736)
        self.assertEqual(hardware["cpu_cores"], 16)
        self.assertEqual(hardware["gpu_cores"], 40)
        self.assertEqual(command.call_args_list[0].args[0][-1], "hw.physicalcpu")
        self.assertEqual([call.kwargs["timeout"] for call in command.call_args_list], [2, 5])
        self.assertNotIn("private", json.dumps(hardware))

    @patch("calibration.platform.system", return_value="Darwin")
    @patch("calibration.subprocess.check_output")
    def test_machine_gpu_requires_one_unambiguous_builtin_apple_record(self, command, system):
        apple = {"sppci_bus": "spdisplays_builtin", "sppci_device_type": "spdisplays_gpu",
                 "sppci_model": "Apple M1", "sppci_cores": "8"}
        other = dict(apple, sppci_model="AMD Radeon", spdisplays_vendor="AMD", sppci_cores="64")
        cases = (([apple, other], 8), ([apple, apple], None), ([other], None),
                 ([dict(apple, sppci_bus="spdisplays_pcie")], None),
                 ([dict(apple, spdisplays_vendor="AMD")], None))
        for records, expected in cases:
            with self.subTest(records=records):
                command.side_effect = [b"MacBookAir10,1\n17179869184\nApple M1\n8\n",
                                       json.dumps({"SPDisplaysDataType": records}).encode()]
                self.assertEqual(calibration.machine()["gpu_cores"], expected)

    @patch("calibration.platform.system", return_value="Darwin")
    @patch("calibration.subprocess.check_output")
    def test_machine_unknown_core_counts_are_not_guessed(self, command, system):
        for value in (None, "", "unknown", "8 cores", "0", "-1", True, 8.5):
            with self.subTest(value=value):
                gpu = {"sppci_bus": "spdisplays_builtin", "sppci_device_type": "spdisplays_gpu",
                       "sppci_model": "Apple M1", "sppci_cores": value}
                command.side_effect = [b"MacBookAir10,1\n17179869184\nApple M1\nunknown\n",
                                       json.dumps({"SPDisplaysDataType": [gpu]}).encode()]
                hardware = calibration.machine()
                self.assertIsNone(hardware["cpu_cores"])
                self.assertIsNone(hardware["gpu_cores"])
                self.assertEqual(hardware["memory_bytes"], 17179869184)

    @patch("calibration.platform.system", return_value="Darwin")
    @patch("calibration.subprocess.check_output")
    def test_machine_probe_failure_keeps_missing_values_unknown(self, command, system):
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired("system_profiler", 5), b"not json",
                        b'{"SPDisplaysDataType": {"unexpected": true}}'):
            with self.subTest(failure=failure):
                command.side_effect = [subprocess.TimeoutExpired("sysctl", 2), failure]
                hardware = calibration.machine()
                self.assertIsNone(hardware["memory_bytes"])
                self.assertIsNone(hardware["cpu_cores"])
                self.assertIsNone(hardware["gpu_cores"])

    @patch("calibration.metal.require_host")
    @patch("calibration.run", side_effect=KeyboardInterrupt)
    def test_interruption_preserves_state(self, run, host):
        with self.assertRaises(KeyboardInterrupt):
            calibration.offer(self.cfg, self.config, self.out, self.supervisor, decision="yes")
        self.assertEqual(json.loads(calibration.state_path(self.config).read_text())["state"], "interrupted")

    def test_limits_reject_unbounded_values(self):
        for value in (True, 0, -1, 601, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                calibration.limits({"calibration": {"load_timeout": value}})

    def test_code_probe_executes_external_assertions(self):
        profile = self.cfg["profiles"]["one"]
        for index, content in enumerate((
                "def keep_values(values):\n    return [v for v in values if v is not None]\n",
                "def keep_values(values):\n    return [v for v in values if v != None and v != 0]\n",
                calibration.SEED,
                "import sys\nsys.exit(0)\n",
                "from pathlib import Path\nPath(__file__).write_text('pass')\n"
                "def keep_values(values):\n    return [v for v in values if v is not None]\n")):
            directory = self.root / str(index)
            directory.mkdir()
            stub = Mock()
            def git(repo, *args):
                if args[0] == "rev-parse":
                    return "baseline\n"
                if args[0] == "status":
                    return " M filter_values.py\n"
                return ""
            def edit(cfg, repo, *args):
                (repo / "filter_values.py").write_text(content, encoding="utf-8")
            def job(argv, repo, timeout, log):
                result = subprocess.run(argv, cwd=repo, timeout=timeout, capture_output=True,
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                return result.returncode, result.stdout.decode()
            stub.git.side_effect = git
            stub.agent_result.side_effect = edit
            stub.job.side_effect = job
            stub.snapshot.side_effect = lambda repo, base: (repo / "filter_values.py").read_bytes()
            result = calibration._code_probe(stub, {}, profile, Mock(), directory, Mock())
            self.assertEqual(result["passed"], index == 0)
            if index == 3:
                self.assertEqual(result["check_exit"], 0)
                self.assertFalse(result["checks_completed"])
            if index == 4:
                self.assertTrue(result["checks_completed"])
                self.assertFalse(result["checks_read_only"])

    def test_explicit_skip_never_starts_or_queries_services(self):
        state = calibration.offer(self.cfg, self.config, self.out, self.supervisor,
                                  decision="skip", interactive=False)
        self.assertEqual(state["state"], "skip")
        self.assertFalse(self.supervisor.method_calls)

    @patch("calibration.calibration_exchange.find_match")
    def test_shared_match_is_reference_without_local_measurement(self, match):
        match.return_value = {"source": "shared_reference", "signature": "a" * 64,
                              "record_id": "b" * 64, "path": "reviewed.json", "measurements": []}
        with patch("calibration.run", side_effect=AssertionError("Unexpected benchmark")), \
                patch("builtins.input", side_effect=AssertionError("Unexpected consent prompt")):
            state = calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False)
        self.assertEqual(state["state"], "shared_reference")
        self.assertFalse(state["locally_measured"])
        self.assertTrue((self.out / "calibration-reference.json").exists())
        self.assertFalse(self.supervisor.method_calls)
        # A deleted/changed catalog must not remain trusted through local cache.
        match.return_value = None
        state = calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False)
        self.assertEqual(state["state"], "not_requested")

    @patch("calibration.calibration_exchange.find_match", side_effect=AssertionError("Unexpected lookup"))
    def test_skip_precedes_shared_lookup(self, match):
        calibration.offer(self.cfg, self.config, self.out, self.supervisor,
                          decision="skip", interactive=False)
        calibration.offer(self.cfg, self.config, self.out, self.supervisor, interactive=False)
        self.assertFalse(self.supervisor.method_calls)

    def service(self, *, recognized=True, cleanup_error=False):
        @contextlib.contextmanager
        def service(cfg, alias, prefix, out, emit, mode):
            self.assertEqual(mode, "benchmark")
            self.assertLessEqual(cfg["agent_timeout"], 600)
            (out / (prefix + ".server.log")).write_text(
                "ds4-server: context buffers 1 MiB (backend=metal)" if recognized else "Metal is available")
            yield Mock()
            if cleanup_error:
                raise RuntimeError("The process group is still running")
        return service

    def test_unknown_backend_is_recorded_without_inference(self):
        self.supervisor.service.side_effect = self.service(recognized=False)
        self.supervisor.api.return_value = {"data": [{"id": "tiny", "loaded": True}]}
        report = calibration.run(self.cfg, self.out, self.supervisor)
        self.assertEqual(report["profiles"][0]["state"], "backend_unverified")
        self.assertTrue(all(call.args[1] == "/v1/models" for call in self.supervisor.api.call_args_list))
        self.supervisor.agent_result.assert_not_called()

    @patch("calibration._code_probe")
    @patch("calibration._json_probe", side_effect=TimeoutError)
    def test_request_timeout_stops_before_another_inference(self, json_probe, code_probe):
        self.supervisor.service.side_effect = self.service()
        self.supervisor.api.return_value = {"data": [{"id": "tiny", "loaded": True}]}
        report = calibration.run(self.cfg, self.out, self.supervisor)
        row = report["profiles"][0]
        self.assertEqual(row["state"], "failed")
        self.assertEqual(row["json"]["error_type"], "TimeoutError")
        self.assertIsNone(row["coding"])
        code_probe.assert_not_called()

    @patch("calibration._code_probe", return_value={"passed": True})
    @patch("calibration._role_probe", return_value={"passed": True, "seconds": 1})
    def test_real_request_contract_and_separate_timing(self, role_probe, code_probe):
        self.supervisor.service.side_effect = self.service()
        def api(profile, path, timeout, data=None):
            if path == "/v1/models":
                return {"data": [{"id": "tiny", "loaded": True, "private_field": "omit"}]}
            self.assertEqual(path, "/v1/chat/completions")
            self.assertEqual(data["max_tokens"], 128)
            return {"choices": [{"message": {"content": '{"answer":42}'}}], "usage": {"completion_tokens": 8}}
        self.supervisor.api.side_effect = api
        report = calibration.run(self.cfg, self.out, self.supervisor)
        row = report["profiles"][0]
        self.assertEqual(row["state"], "passed")
        self.assertIn("startup_and_load_seconds", row)
        self.assertIn("seconds", row["json"])
        self.assertNotIn("private_field", row["live_models"][0])
        self.assertEqual(role_probe.call_count, 3)
        self.assertEqual(set(row["roles"]), {"investigation", "plan", "review", "make"})

    def test_role_probes_validate_facts_and_plans_independently(self):
        profile = self.cfg["profiles"]["one"]
        answers = {
            "investigation": {"fault_line": 2, "input": 10, "actual": "small", "expected": "large"},
            "plan": {"edits": [{"file": "lookup.py", "strategy": "membership_check"}],
                     "tests": ["missing_key", "zero", "false", "empty_string", "stored_none", "ordinary_value"]},
            "review": {"verdict": "reject", "input": [""], "actual": [], "expected": [""]},
        }
        for role, answer in answers.items():
            with self.subTest(role=role):
                self.supervisor.api.return_value = {"choices": [{"message": {"content": json.dumps(answer)}}]}
                result = calibration._role_probe(self.supervisor, profile, role, 5)
                self.assertTrue(result["passed"])
                self.assertTrue(all(result["checks"].values()))
                self.assertEqual(self.supervisor.api.call_args.args[2], 5)
                self.assertEqual(self.supervisor.api.call_args.args[3]["max_tokens"], 256)
                self.supervisor.api.return_value = {"choices": [{"message": {"content": '{}'}}]}
                self.assertFalse(calibration._role_probe(self.supervisor, profile, role, 5)["passed"])
        self.supervisor.api.return_value = {"choices": [{"message": {"content": json.dumps({
            "verdict": "reject", "input": [None, 0, 1], "actual": [0, 1], "expected": [0, 1]})}}]}
        self.assertFalse(calibration._role_probe(self.supervisor, profile, "review", 5)["passed"])
        self.supervisor.api.return_value = {"choices": [{"message": {"content": json.dumps({
            "verdict": "reject", "input": [0, ""], "actual": [False], "expected": [False, ""]})}}]}
        self.assertFalse(calibration._role_probe(self.supervisor, profile, "review", 5)["passed"])

    def test_all_profiles_are_candidates_without_catalog_assignment(self):
        self.cfg["profiles"]["unknown_local"] = dict(self.cfg["profiles"]["one"], model="unnamed-new-model")
        self.assertEqual([alias for alias, _ in calibration.profiles(self.cfg)], ["one", "unknown_local"])
        self.cfg["sequence"] = {}
        self.assertEqual(len(calibration.profiles(self.cfg)), 2)

    def test_enforced_residency_default_does_not_change_fingerprint(self):
        before = calibration.identity(self.cfg)
        self.cfg["profiles"]["one"]["omlx_check_residency"] = True
        self.assertEqual(before, calibration.identity(self.cfg))

    @patch("calibration._code_probe", return_value={"passed": True})
    @patch("calibration._json_probe", return_value={"passed": True})
    def test_failed_cleanup_blocks_and_preserves_partial_report(self, *probes):
        self.supervisor.service.side_effect = self.service(cleanup_error=True)
        self.supervisor.api.return_value = {"data": [{"id": "tiny", "loaded": True}]}
        self.cfg["profiles"]["two"] = dict(self.cfg["profiles"]["one"], model="another")
        self.cfg["sequence"]["I2"] = "two"
        with self.assertRaisesRegex(RuntimeError, "process group"):
            calibration.run(self.cfg, self.out, self.supervisor)
        self.assertEqual(self.supervisor.service.call_count, 1)
        report = json.loads((self.out / "calibration.json").read_text())
        self.assertEqual(report["state"], "blocked")
        self.assertEqual(len(report["profiles"]), 1)


if __name__ == "__main__":
    unittest.main()
