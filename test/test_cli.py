"""CLI consent, cycle selection and platform boundaries without service processes."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if os.name == "posix":
    from test.fixtures.filegnos import fake_filegnos
    import calibration
    import smoa


class Input(io.StringIO):
    def __init__(self, value="", *, tty=False):
        super().__init__(value)
        self.tty = tty

    def isatty(self):
        return self.tty


@unittest.skipUnless(os.name == "posix", "Requires the POSIX supervisor")
class CLITest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(fake_filegnos())
        self.config = self.root / "mac.json"
        self.out = self.root / "run"
        self.cfg = {
            "repository": str(self.root / "project"),
            "checks": [["unused-test-command"]],
            "sequence": {f"{role}{cycle}": "first" if cycle == 1 else "review"
                         for cycle in (1, 2) for role in "IPM"},
            "profiles": {alias: {
                "engine": "omlx", "backend": "metal", "model": alias,
                "port": 8123, "start": ["unused-test-engine"],
                "opencode_model": "stub/" + alias,
            } for alias in ("first", "review")},
        }
        self.enterContext(patch("pathlib.Path.home", return_value=self.root))
        self.enterContext(patch("installer.config_path", return_value=self.config))
        self.host = self.enterContext(patch("metal.require_host"))
        self.enterContext(patch("calibration.machine", return_value={"system": "test", "machine": "fixture"}))
        self.real_offer = calibration.offer
        self.offer = self.enterContext(patch("calibration.offer", return_value={"state": "skip"}))
        self.run = self.enterContext(patch("smoa.run"))
        self.launch = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Unexpected process")))
        old_umask = os.umask(0o077)
        self.addCleanup(os.umask, old_umask)

    def invoke(self, mode, *args, stdin=None):
        self.config.write_text(json.dumps(self.cfg))
        argv = ["smoa.py", mode, "--out", str(self.out), *args]
        with patch("sys.argv", argv), patch("sys.stdin", stdin or Input()), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return smoa.main()

    def report(self, *, fastest="review"):
        """Matching measured fixture; no model, engine or host process is needed."""
        report = self.root / "calibration.json"
        report.write_text(json.dumps({
            "state": "completed", "protocol": calibration.PROTOCOL,
            "fingerprint": calibration.identity(self.cfg),
            "profiles": [{
                "alias": alias, "engine": profile["engine"], "model": profile["model"],
                "state": "passed", "metal": {"backend": "metal", "verified": True},
                "roles": {role: {"passed": True, "seconds": 1 if alias == fastest else 10,
                                  "checks": {"independent_assertion": True}, "scope": "CLI fixture"}
                          for role in ("investigation", "plan", "review", "make")},
            } for alias, profile in self.cfg["profiles"].items()],
        }))
        return report

    def test_unsupported_platform_stops_before_preparation(self):
        with patch("sys.platform", "unsupported"), patch("sys.argv", ["smoa.py", "prepare-setup"]), \
                patch("filegnos_setup.prepare") as prepare, self.assertRaisesRegex(SystemExit, "Linux and macOS"):
            smoa.main()
        prepare.assert_not_called()

    def test_platform_guard_precedes_launches_and_output(self):
        self.host.side_effect = RuntimeError("Metal host required")
        for mode in ("run", "probe", "benchmark"):
            with self.subTest(mode=mode), self.assertRaisesRegex(RuntimeError, "Metal host"):
                self.invoke(mode)
            self.assertFalse(self.out.exists())
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_explicit_benchmark_consent_does_not_run_project(self):
        del self.cfg["repository"]
        del self.cfg["checks"]
        self.offer.return_value = {"state": "completed", "passed": 2, "total": 2,
                                   "report": str(self.out / "calibration.json")}
        with patch("role_selection.configure", side_effect=lambda cfg, *_args, **_kwargs: cfg):
            self.invoke("benchmark", "--yes")
        self.host.assert_called_once()
        self.offer.assert_called_once()
        self.assertEqual(self.offer.call_args.kwargs,
                         {"decision": "yes", "interactive": False, "force": True})
        self.assertEqual(self.offer.call_args.args[1:3], (self.config, self.out))
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_benchmark_failed_profiles_return_failure(self):
        self.offer.return_value = {"state": "completed", "passed": 0, "total": 2,
                                   "report": str(self.out / "calibration.json")}
        with patch("role_selection.configure", side_effect=lambda cfg, *_args, **_kwargs: cfg), \
                self.assertRaisesRegex(RuntimeError, "unsuccessful profiles"):
            self.invoke("benchmark", "--yes")
        self.run.assert_not_called()

    def test_noninteractive_benchmark_requires_explicit_consent(self):
        self.offer.side_effect = self.real_offer
        with patch("calibration.machine", return_value={"system": "test", "machine": "fixture"}), \
                self.assertRaisesRegex(ValueError, "--yes"):
            self.invoke("benchmark")
        self.assertEqual(self.offer.call_args.kwargs,
                         {"decision": None, "interactive": False, "force": True})
        self.assertFalse(calibration.state_path(self.config).exists())
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_skip_calibration_is_forwarded_without_changing_default_cycles(self):
        chosen = dict(self.cfg["sequence"], I2="first", M1="review")
        self.cfg["sequence"] = chosen.copy()
        with patch("role_selection.configure", side_effect=AssertionError("Unexpected role selection")):
            self.invoke("run", "--skip-calibration", "--prompt", "Fix the fixture")
        self.assertEqual(self.offer.call_args.kwargs,
                         {"decision": "skip", "interactive": False, "force": False})
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0]["cycles"], 2)
        self.assertEqual(self.run.call_args.args[0]["brief"], "Fix the fixture")
        self.assertEqual(self.run.call_args.args[0]["sequence"], chosen)
        self.launch.assert_not_called()

    def test_skip_calibration_does_not_require_unused_candidate_credentials(self):
        self.cfg["sequence"] = {phase: "first" for phase in self.cfg["sequence"]}
        self.cfg["profiles"]["review"]["key_env"] = "UNSET_UNUSED_CANDIDATE_KEY"
        self.offer.side_effect = self.real_offer
        with patch.dict(os.environ, {}, clear=True), \
                patch("calibration.run", side_effect=AssertionError("Unexpected benchmark")) as benchmark, \
                patch("role_selection.configure", side_effect=AssertionError("Unexpected role selection")):
            self.invoke("run", "--skip-calibration", "--cycles", "2", "--prompt", "Use the assigned model")
            active = smoa.validate_run(self.run.call_args.args[0], "run")
        self.run.assert_called_once()
        self.assertEqual(set(active["profiles"]), {"first"})
        self.assertEqual(set(self.offer.call_args.args[0]["profiles"]), {"first", "review"})
        self.assertEqual(json.loads(calibration.state_path(self.config).read_text())["state"], "skip")
        benchmark.assert_not_called()
        self.launch.assert_not_called()

    def test_cached_calibration_does_not_require_unused_candidate_credentials(self):
        self.cfg["sequence"] = {phase: "first" for phase in self.cfg["sequence"]}
        self.cfg["profiles"]["review"]["key_env"] = "UNSET_UNUSED_CANDIDATE_KEY"
        self.offer.side_effect = self.real_offer
        with patch.dict(os.environ, {}, clear=True), \
                patch("calibration.run", side_effect=AssertionError("Unexpected benchmark")) as benchmark, \
                patch("builtins.input", side_effect=AssertionError("Unexpected unattended selection")):
            report = self.report()
            remembered = calibration.state_path(self.config)
            calibration._write(remembered, {
                "state": "completed", "protocol": calibration.PROTOCOL,
                "fingerprint": calibration.identity(self.cfg), "report": str(report),
                "passed": 2, "total": 2,
            })
            previous = remembered.read_bytes()
            self.invoke("run", "--cycles", "2", "--prompt", "Use the assigned model")
            active = smoa.validate_run(self.run.call_args.args[0], "run")
        self.run.assert_called_once()
        self.assertEqual(set(active["profiles"]), {"first"})
        self.assertEqual(self.run.call_args.args[0]["sequence"], self.cfg["sequence"])
        self.assertEqual(remembered.read_bytes(), previous)
        self.assertTrue(json.loads((self.out / "role-proposal.json").read_text())["evidence_usable"])
        self.assertFalse((self.out / "selected-config.json").exists())
        benchmark.assert_not_called()
        self.launch.assert_not_called()

    def test_candidate_only_benchmark_includes_unassigned_non_catalog_models(self):
        self.cfg["sequence"] = {}
        self.cfg["profiles"]["local_experiment"] = dict(
            self.cfg["profiles"]["first"], model="unknown-user-trained-Q6",
            opencode_model="local/my-experiment")
        report = self.report(fastest="local_experiment")
        self.offer.return_value = {"state": "completed", "passed": 3, "total": 3, "report": str(report)}
        with patch("builtins.input", side_effect=AssertionError("Unexpected noninteractive selection")):
            self.invoke("benchmark", "--yes")
        checked = self.offer.call_args.args[0]
        self.assertEqual(checked["sequence"], {})
        self.assertEqual(set(checked["profiles"]), {"first", "review", "local_experiment"})
        self.assertEqual(dict(calibration.profiles(checked))["local_experiment"]["model"],
                         "unknown-user-trained-Q6")
        proposal = json.loads((self.out / "role-proposal.json").read_text())
        self.assertEqual(set(proposal["candidates"]), set(checked["profiles"]))
        self.assertEqual(proposal["phases"]["M1"]["recommended"], "local_experiment")
        self.assertEqual(json.loads(self.config.read_text())["sequence"], {})
        self.assertFalse((self.out / "selected-config.json").exists())
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_partial_role_mapping_can_be_benchmarked_before_confirmation(self):
        self.cfg["sequence"] = {"I1": "first"}
        report = self.report()
        self.offer.return_value = {"state": "completed", "passed": 2, "total": 2, "report": str(report)}
        with patch("builtins.input", side_effect=AssertionError("Unexpected unattended selection")):
            self.invoke("benchmark", "--yes")
        checked = self.offer.call_args.args[0]
        self.assertEqual(checked["sequence"], {"I1": "first"})
        self.assertEqual(set(checked["profiles"]), {"first", "review"})
        proposal = json.loads((self.out / "role-proposal.json").read_text())
        self.assertIsNone(proposal["phases"]["P1"]["current"])
        self.assertEqual(proposal["phases"]["P1"]["recommended"], "review")
        self.assertEqual(json.loads(self.config.read_text())["sequence"], {"I1": "first"})
        self.assertFalse((self.out / "selected-config.json").exists())
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_roles_command_preserves_partial_mapping_until_confirmation(self):
        self.cfg["sequence"] = {"I1": "first"}
        report = self.report()
        with patch("builtins.input", side_effect=AssertionError("Unexpected unattended selection")):
            self.invoke("roles", str(self.config), "--report", str(report))
        self.assertFalse((self.out / "selected-config.json").exists())
        self.assertEqual(json.loads(self.config.read_text())["sequence"], {"I1": "first"})
        self.out = self.root / "confirmed-roles"
        with patch("builtins.input", return_value="yes") as ask:
            self.invoke("roles", str(self.config), "--report", str(report), stdin=Input(tty=True))
        ask.assert_called_once()
        chosen = json.loads((self.out / "selected-config.json").read_text())
        self.assertEqual(chosen["sequence"], {phase: "review" for phase in smoa.PHASES})
        self.assertEqual(json.loads(self.config.read_text())["sequence"], {"I1": "first"})
        self.host.assert_not_called()
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_roles_command_needs_no_metal_host_or_inference_and_does_not_autoapply(self):
        report = self.report()
        with patch("builtins.input", side_effect=AssertionError("Unexpected noninteractive selection")):
            self.invoke("roles", str(self.config), "--report", str(report))
        proposal = json.loads((self.out / "role-proposal.json").read_text())
        self.assertEqual(proposal["phases"]["M1"]["current"], "first")
        self.assertEqual(proposal["phases"]["M1"]["recommended"], "review")
        self.assertEqual(json.loads(self.config.read_text())["sequence"], self.cfg["sequence"])
        self.assertFalse((self.out / "selected-config.json").exists())
        self.assertFalse((self.out / "role-selection.json").exists())
        self.host.assert_not_called()
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_roles_confirmation_writes_reusable_configuration_used_by_run(self):
        report = self.report()
        original = self.cfg["sequence"].copy()
        with patch("builtins.input", side_effect=["change", "I2", "first", "yes"]):
            self.invoke("roles", str(self.config), "--report", str(report), stdin=Input(tty=True))
        selected = self.out / "selected-config.json"
        chosen = json.loads(selected.read_text())
        expected = {phase: "first" if phase == "I2" else "review" for phase in original}
        self.assertEqual(chosen["sequence"], expected)
        self.assertEqual(json.loads(self.config.read_text())["sequence"], original)
        self.assertEqual(selected.stat().st_mode & 0o777, 0o600)
        self.host.assert_not_called()
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.out = self.root / "next-run"
        with patch("builtins.input", side_effect=AssertionError("Unexpected unattended selection")):
            self.invoke("run", str(selected), "--skip-calibration", "--prompt", "Use the chosen models")
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0]["sequence"], expected)
        self.assertEqual(self.run.call_args.args[0]["brief"], "Use the chosen models")
        self.assertEqual(json.loads(selected.read_text())["sequence"], expected)
        self.launch.assert_not_called()

    def test_cancelled_role_selection_writes_no_selected_configuration(self):
        report = self.report()
        original = self.cfg["sequence"].copy()
        with patch("builtins.input", return_value="cancel") as ask:
            self.invoke("roles", str(self.config), "--report", str(report), stdin=Input(tty=True))
        ask.assert_called_once()
        self.assertTrue((self.out / "role-results.md").is_file())
        self.assertFalse((self.out / "selected-config.json").exists())
        self.assertFalse((self.out / "role-selection.json").exists())
        self.assertEqual(json.loads(self.config.read_text())["sequence"], original)
        self.host.assert_not_called()
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_lower_cycle_confirmation_preserves_reusable_roles_and_fallbacks(self):
        self.cfg["cycles"] = 1
        self.cfg["sequence"]["P3"] = "first"
        self.cfg["fallbacks"] = {"M2": "first", "M3": "review"}
        report = self.report()
        # An inactive draft must survive saving without becoming a benchmark candidate.
        self.cfg["profiles"]["draft"] = {"engine": "dwarfstar", "start": ["CHANGE_BIN"]}
        self.cfg["sequence"]["P4"] = "draft"
        self.cfg["fallbacks"]["M4"] = "draft"
        original = json.loads(json.dumps(self.cfg))
        for mode in ("roles", "benchmark", "run"):
            with self.subTest(mode=mode):
                self.out = self.root / (mode + "-one-cycle")
                self.offer.return_value = {"state": "completed", "passed": 2, "total": 2, "report": str(report)}
                args = (str(self.config), "--report", str(report)) if mode == "roles" else (
                    ("--prompt", "Keep all saved assignments") if mode == "run" else ())
                with patch("builtins.input", return_value="yes"):
                    self.invoke(mode, *args, "--cycles", "1", stdin=Input(tty=True))
                selected = self.out / "selected-config.json"
                chosen = json.loads(selected.read_text())
                self.assertEqual(chosen["cycles"], 1)
                for phase in ("I1", "P1", "M1"):
                    self.assertEqual(chosen["sequence"][phase], "review")
                for phase in ("I2", "P2", "M2", "P3", "P4"):
                    self.assertEqual(chosen["sequence"][phase], original["sequence"][phase])
                self.assertEqual(chosen["fallbacks"], original["fallbacks"])
                self.assertEqual(chosen["profiles"]["draft"], original["profiles"]["draft"])
                saved = json.loads((self.out / "role-selection.json").read_text())
                self.assertEqual(saved["sequence"], chosen["sequence"])
                self.assertTrue(saved["fallbacks_unchanged"])
                candidates = smoa.calibration_candidates(chosen)
                self.assertNotIn("draft", candidates["profiles"])
                remembered = json.loads(calibration.state_path(selected).read_text())
                self.assertEqual(remembered["fingerprint"], calibration.identity(candidates))
                active = smoa.cycle_config(dict(chosen, cycles=3))
                self.assertEqual(active["sequence"]["P3"], "first")
                self.assertEqual(active["fallbacks"], {"M2": "first", "M3": "review"})
                self.assertEqual(json.loads(self.config.read_text()), original)
        self.launch.assert_not_called()

    def test_confirmed_calibration_mapping_changes_the_immediate_run(self):
        report = self.report()
        self.offer.return_value = {"state": "completed", "passed": 2, "total": 2, "report": str(report)}
        with patch("builtins.input", return_value="yes") as ask:
            self.invoke("run", "--cycles", "2", "--prompt", "Fix the fixture", stdin=Input(tty=True))
        ask.assert_called_once()
        expected = {phase: "review" for phase in self.cfg["sequence"]}
        self.assertEqual(self.run.call_args.args[0]["sequence"], expected)
        self.assertEqual(json.loads((self.out / "selected-config.json").read_text())["sequence"], expected)
        self.assertEqual(json.loads(self.config.read_text())["sequence"], self.cfg["sequence"])
        self.launch.assert_not_called()

    def test_prompt_from_stdin_never_opens_menu_even_on_terminal(self):
        self.cfg["cycles"] = 3
        with patch("builtins.input", side_effect=AssertionError("Unexpected menu")):
            self.invoke("run", "--prompt-file", "-", stdin=Input("Task from stdin", tty=True))
        self.assertFalse(self.offer.call_args.kwargs["interactive"])
        self.assertEqual(self.run.call_args.args[0]["cycles"], 3)
        self.assertEqual(self.run.call_args.args[0]["brief"], "Task from stdin")

    def test_cycle_override_selects_only_active_profiles(self):
        self.cfg["cycles"] = 3
        self.cfg["sequence"]["P3"] = "review"
        # This unused draft would fail profile validation if the active subset
        # were not resolved before calibration or execution.
        self.cfg["profiles"]["review"] = {"model": "CHANGE_REVIEW_MODEL"}
        with patch("builtins.input", side_effect=AssertionError("Unexpected menu")):
            self.invoke("run", "--cycles", "1", "--prompt", "Fix the fixture", stdin=Input(tty=True))
        checked = self.offer.call_args.args[0]
        self.assertEqual(checked["cycles"], 1)
        self.assertEqual(set(checked["profiles"]), {"first"})
        self.assertEqual(set(checked["sequence"]), {"I1", "P1", "M1"})
        self.run.assert_called_once()
        # validate_run is real in main; also verify the config supplied to run
        # resolves to the same usable one-cycle subset.
        active = smoa.validate_run(self.run.call_args.args[0], "run")
        self.assertEqual(set(active["profiles"]), {"first"})

    def test_selected_placeholder_fails_before_calibration(self):
        self.cfg["profiles"]["first"]["model"] = "CHANGE_FIRST_MODEL"
        with self.assertRaisesRegex(ValueError, "Selected configuration incomplete: profiles.first.model") as error:
            self.invoke("run", "--cycles", "1", "--prompt", "Fix the fixture")
        self.assertIn("install_prompt.zsh", str(error.exception))
        self.assertNotIn("CHANGE_FIRST_MODEL", str(error.exception))
        self.offer.assert_not_called()
        self.run.assert_not_called()
        self.launch.assert_not_called()

    def test_nonmetal_configuration_fails_before_calibration(self):
        self.cfg["backend"] = "cpu"
        with self.assertRaisesRegex(ValueError, "Only backend='metal'"):
            self.invoke("run", "--cycles", "1", "--prompt", "Fix the fixture")
        self.offer.assert_not_called()
        self.run.assert_not_called()

    def test_output_inside_project_rejected_before_calibration_or_creation(self):
        self.out = Path(self.cfg["repository"]) / "benchmark-output"
        with self.assertRaisesRegex(ValueError, "outside the repository"):
            self.invoke("run", "--cycles", "1", "--prompt", "Fix the fixture")
        self.assertFalse(self.out.exists())
        self.offer.assert_not_called()
        self.launch.assert_not_called()
        self.run.assert_not_called()

    def test_interactive_generated_default_still_offers_cycle_menu(self):
        self.cfg["cycles"] = 2
        with patch("builtins.input", return_value="1") as ask:
            self.invoke("run", "--prompt", "Fix the fixture", stdin=Input(tty=True))
        ask.assert_called_once()
        self.assertIn("IPM cycles", ask.call_args.args[0])
        self.assertEqual(self.run.call_args.args[0]["cycles"], 1)


if __name__ == "__main__":
    unittest.main()
