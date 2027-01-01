"""Regressions for retained guards after removing the native runner and setup UI.

Service/credential cases preserve the contracts previously exercised through
test_smoa, test_credentials and test_service_runtime. Protocol tests exercise
the retained boundaries directly, without a model, Keychain or Temporal server.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import credential_store
import demo
import filegnos_support
import local_providers
import metal
import method
import opencode_client
import supervision
import thermal
from smoa_temporal import engine, runtime


class MethodAndContextTests(unittest.TestCase):
    def test_demo_reports_validate_but_missing_empty_and_fenced_sections_do_not(self):
        for phase, report in demo.REPORTS.items():
            method.validate(phase, report)
        invalid = ["## Actions\nPerformed.\n", "## Actions\n\n## Result\nDone.",
                   "```markdown\n## Actions\nPerformed.\n## Result\nDone.\n```",
                   "## Result\nDone.\n## Actions\nPerformed."]
        for report in invalid:
            with self.subTest(report=report), self.assertRaises(ValueError):
                method.validate("M1", report)

    def test_review_gets_raw_evidence_without_the_previous_plan(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (out / "cycle-1").mkdir()
        (out / "cycle-1/plan.md").write_text("PREVIOUS_PLAN_SHOULD_NOT_BE_ATTACHED")
        for suffix, text in (("diff", "raw diff"), ("untracked", "new-file.py"), ("checks", "Check 1 failed")):
            (out / f"M1.{suffix}").write_text(text)
        prompt, shortened = engine.request(out, "I2", "ORIGINAL_REQUEST")
        self.assertIn("ORIGINAL_REQUEST", prompt)
        self.assertIn("raw diff", prompt)
        self.assertIn("Check 1 failed", prompt)
        self.assertNotIn("PREVIOUS_PLAN_SHOULD_NOT_BE_ATTACHED", prompt)
        self.assertEqual(shortened, [])
        self.assertEqual(method.needs("I3"), ())
        self.assertEqual(method.needs("M3"), ("P3",))

    def test_context_trimming_preserves_request_and_marks_omitted_evidence(self):
        request = "Keep the original request intact."
        prompt, trimmed = supervision.fit_prompt([request], [("diff", "x" * 20000)], 1024, 0)
        self.assertIn(request, prompt)
        self.assertEqual(trimmed, ["diff"])
        self.assertIn("Excerpt shortened", prompt)
        self.assertLessEqual(len(prompt.encode()), 2048)
        with self.assertRaises(supervision.Retryable) as error:
            supervision.fit_prompt(["request" * 1000], [], 512, 0)
        self.assertEqual(error.exception.reason, "prompt_too_large")


class OpenCodeProtocolTests(unittest.TestCase):
    def stream(self, *events):
        return "\n".join(json.dumps(event) for event in events)

    def test_new_standalone_session_and_argument_boundary(self):
        argv = opencode_client.command({"opencode_model": "local/Tiny"}, "I2", "--literal prompt")
        self.assertIn("--standalone", argv)
        self.assertEqual(argv[argv.index("--agent") + 1], "plan")
        self.assertEqual(argv[-2:], ["--", "--literal prompt"])
        self.assertNotIn("--session", argv)
        with self.assertRaises(ValueError):
            opencode_client.command({"opencode_model": "local/Tiny"}, "M1", "x" * (97 * 1024))

    def test_mixed_sessions_tool_errors_and_empty_reports_are_rejected(self):
        good = {"type": "text", "sessionID": "one", "part": {"text": "Report"}}
        bad = [{"type": "text", "sessionID": "two", "part": {"text": "Other"}},
               {"type": "tool_use", "part": {"state": {"status": "error"}}},
               {"type": "error", "error": {"message": "HTTP 401 unauthorized"}}]
        for event in bad:
            with self.subTest(event=event), self.assertRaises(ValueError):
                opencode_client.parse(self.stream(good, event))
        with self.assertRaises(opencode_client.EmptyReportError):
            opencode_client.parse(self.stream({"type": "retry"}))
        self.assertEqual(opencode_client.parse(self.stream({"type": "retry"}, good)), "Report")

    def test_retry_notices_are_not_progress_and_cached_tokens_count(self):
        for event in ({"type": "retry"}, {"type": "background_wait"},
                      {"type": "tool_use", "part": {"state": {"status": "running"}}}):
            self.assertFalse(opencode_client.event_info(json.dumps(event))["progress"])
        event = {"type": "step_finish", "part": {"reason": "tool-calls", "tokens": {
            "input": 10, "output": 5, "cache": {"read": 100, "write": 20}}}}
        parsed = opencode_client.event_info(json.dumps(event))
        self.assertEqual(parsed["input_tokens"], 130)
        self.assertEqual(parsed["output_tokens"], 5)
        self.assertTrue(parsed["continuing"])
        event["part"]["tokens"]["input"] = True
        self.assertIsNone(opencode_client.event_info(json.dumps(event))["input_tokens"])

    def test_retryable_errors_remain_distinct_from_auth_and_configuration(self):
        self.assertEqual(opencode_client.classify_error("Maximum context length exceeded"), "context_limit")
        self.assertEqual(opencode_client.classify_error("Request failed with status 503"), "request_error")
        for text in ("Request failed with status 401", "Invalid model configuration", "Tool execution error"):
            self.assertIsNone(opencode_client.classify_error(text))


class MetalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "server.log"

    def test_configuration_or_generic_metal_mention_is_not_runtime_evidence(self):
        profile = {"engine": "dwarfstar", "model": "Tiny", "start": ["server", "--metal"]}
        self.log.write_text("Metal is available; compiled with Metal support\n")
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(profile, self.log)
        self.log.write_text("ds4-server: context buffers allocated backend=metal\n")
        self.assertTrue(metal.verify(profile, self.log)["verified"])
        self.log.write_text("ds4-server: context buffers allocated backend=cpu\n")
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(profile, self.log)

    def test_only_exact_loaded_model_can_establish_backend(self):
        self.log.write_text("")
        profile = {"engine": "omlx", "model": "Tiny", "start": ["server"]}
        invalid = [[{"id": "Other", "loaded": True, "backend": "metal"}],
                   [{"id": "Tiny", "loaded": False, "backend": "metal"}],
                   [{"id": "Tiny", "loaded": True, "backend": "metal"}] * 2]
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaises(metal.BackendUnverified):
                metal.verify(profile, self.log, api=lambda *args: {"data": rows})
        valid = {"data": [{"id": "Tiny", "loaded": True, "backend": "metal"}]}
        self.assertTrue(metal.verify(profile, self.log, api=lambda *args: valid)["verified"])

    def test_gguf_offload_needs_both_nonzero_layers_and_metal_buffer(self):
        profile = {"engine": "unsloth", "model": "Tiny", "start": ["server"]}
        for text in ("offloaded 4/4 layers to GPU", "Metal model buffer size = 25.0 MiB",
                     "offloaded 0/4 layers to GPU\nMetal model buffer size = 25.0 MiB"):
            self.log.write_text(text)
            with self.assertRaises(metal.BackendUnverified):
                metal.verify(profile, self.log)
        self.log.write_text("offloaded 4/4 layers to GPU\nMetal model buffer size = 25.0 MiB")
        self.assertTrue(metal.verify(profile, self.log)["verified"])
        with self.assertRaises(ValueError):
            metal.validate_profile({"start": ["server", "--backend=cuda"]})


@unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
class ProcessAndServiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_wrong_model_and_loading_timeout_stop_the_owned_server(self):
        for fault, error in (("wrong", RuntimeError), ("never", TimeoutError)):
            with self.subTest(fault=fault):
                cfg = runtime.make_demo_config(self.root)
                cfg["profiles"]["D_M5N"]["start"][-1] = fault
                cfg["load_timeout"] = 1
                with self.assertRaises(error):
                    with engine.service(cfg, "D_M5N", fault, self.root, Mock(), "demo"):
                        self.fail("Unverified model became ready")
                self.assertFalse(engine.occupied(cfg["profiles"]["D_M5N"]["port"]))

    def test_occupied_port_is_not_stopped_or_replaced(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            cfg = {"profiles": {"one": {"port": sock.getsockname()[1]}}}
            with patch.object(engine, "launch", side_effect=AssertionError("Started a duplicate")):
                with self.assertRaises(RuntimeError):
                    engine.assert_idle(cfg)
            self.assertTrue(engine.occupied(sock.getsockname()[1]))

    def test_timed_out_command_stops_child_and_grandchild(self):
        pid_file = self.root / "child.pid"
        script = (
            "import os,signal,subprocess,sys,time\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            "def finish(*args):\n child.wait(timeout=5); sys.exit(0)\n"
            "signal.signal(signal.SIGTERM,finish)\n"
            f"open({str(pid_file)!r},'w').write(str(child.pid))\n"
            "while True: time.sleep(1)\n"
        )
        with self.assertRaises(TimeoutError):
            engine.job([sys.executable, "-B", "-c", script], self.root, 1.5, self.root / "stderr")
        self.assertTrue(pid_file.exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)


class CredentialReferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("credential_store.read", return_value=None))
        self.file = self.root / "opencode.json"
        self.profile = {"engine": "omlx", "model": "coder", "port": 8123,
                        "start": ["unused-engine"], "opencode_model": "omlx/coder", "key_env": "OMLX_API_KEY"}

    def reference(self, value):
        self.file.write_text(json.dumps({"provider": {"omlx": {
            "options": {"baseURL": "http://127.0.0.1:8123/v1", "apiKey": value}, "models": {"coder": {}}}}}))
        self.profile["opencode_auth"] = local_providers.credential_reference(
            [self.file], {"provider": "omlx", "model": "coder", "port": 8123})

    def test_reference_rereads_rotated_secret_without_saving_or_exporting_it(self):
        self.reference("synthetic-private-value")
        self.assertEqual(engine.profile_key(self.profile), "synthetic-private-value")
        self.assertNotIn("synthetic-private-value", json.dumps(self.profile))
        self.reference("rotated-private-value")
        self.assertEqual(engine.profile_key(self.profile), "rotated-private-value")
        self.assertNotIn("OMLX_API_KEY", os.environ)

    def test_keychain_reference_is_injected_only_into_child_environment(self):
        self.reference("{env:ACTUAL_PROVIDER_KEY}")
        secret = "keychain-synthetic-value"
        with patch.object(credential_store, "read", side_effect=lambda name: secret if name == "ACTUAL_PROVIDER_KEY" else None):
            server = Mock()
            server.poll.return_value = None
            with patch.object(engine, "job", return_value=(0, "response")) as job, \
                    patch.object(opencode_client, "parse", return_value="parsed"):
                result = engine.agent_result({}, self.root, self.profile, "I1", "task",
                                             self.root / "client.log", server, 1024, Mock(), False)
            self.assertEqual(result, "parsed")
            self.assertEqual(job.call_args.kwargs["env"]["ACTUAL_PROVIDER_KEY"], secret)
            self.assertEqual(job.call_args.kwargs["env"]["OMLX_API_KEY"], secret)
        self.assertNotIn("ACTUAL_PROVIDER_KEY", os.environ)
        self.assertNotIn(secret, json.dumps(self.profile))


class ThermalAndAdapterTests(unittest.TestCase):
    def test_unknown_thermal_state_does_not_clear_observed_hot_state(self):
        times = iter((0, 0, 1, 2))
        readings = iter(("serious", "unknown", "unknown"))
        with self.assertRaises(thermal.ThermalTimeout):
            thermal.wait_until_cool(2, Mock(), sample=lambda: next(readings),
                                    clock=lambda: next(times), sleep=lambda _: None, interval=1)

    def test_bundled_legacy_adapter_checks_its_digest_without_installing(self):
        self.assertTrue(filegnos_support.verified_wheel().is_file())
        with patch.object(Path, "open", return_value=io.BytesIO(b"invalid-wheel")):
            with self.assertRaisesRegex(RuntimeError, "integrity"):
                filegnos_support.verified_wheel()


if __name__ == "__main__":
    unittest.main()
