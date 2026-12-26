"""Selection follows measured role evidence and explicit operator approval."""
import copy
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import calibration
import role_selection


class RoleSelectionTest(unittest.TestCase):
    def setUp(self):
        redirect = contextlib.redirect_stdout(io.StringIO())
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        self.cfg = {"cycles": 2, "profiles": {
            alias: {"engine": "dwarfstar", "model": alias + "-model", "start": ["missing"]}
            for alias in ("current", "new_local", "unmeasured")},
            "sequence": {phase: "current" for phase in ("I1", "P1", "M1", "I2", "P2", "M2")},
            "fallbacks": {"M2": "current"}}
        self.report = {"protocol": calibration.PROTOCOL, "state": "completed", "profiles": [
            self.row("current", {"investigation": (True, 3), "plan": (True, 1), "make": (True, 4), "review": (False, 1)}),
            self.row("new_local", {"investigation": (True, 1), "plan": (False, 1), "make": (True, 2), "review": (True, 2)})]}

    def row(self, alias, scores):
        return {"alias": alias, "engine": "dwarfstar", "model": alias + "-model", "state": "failed",
                "metal": {"backend": "metal", "verified": True},
                "roles": {role: {"passed": passed, "seconds": seconds, "checks": {"case": passed}}
                          for role, (passed, seconds) in scores.items()},
                "weights": [{"metadata": {"quantization": {"file_type": 15}}}]}

    def local_state(self, *, stale=False):
        report = dict(self.report, fingerprint="stale" if stale else calibration.identity(self.cfg))
        path = self.out / "calibration.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return {"state": "completed", "report": str(path)}

    def test_roles_rank_independently_without_family_hardcodes(self):
        before = copy.deepcopy(self.cfg)
        result = role_selection.propose(self.cfg, self.report)
        phases = result["phases"]
        self.assertEqual(phases["I1"]["recommended"], "new_local")
        self.assertEqual(phases["P1"]["recommended"], "current")
        self.assertEqual(phases["I2"]["recommended"], "new_local")
        self.assertEqual(phases["M2"]["recommended"], "new_local")
        self.assertEqual(self.cfg, before)
        self.assertEqual(result["candidates"]["unmeasured"]["roles"]["plan"]["status"], "unknown")

    def test_unknown_roles_are_not_inferred_from_successful_coding(self):
        self.report["profiles"] = [dict(self.row("new_local", {}), coding={"passed": True, "seconds": 1})]
        result = role_selection.propose(self.cfg, self.report)
        self.assertTrue(all(choice["recommended"] == "current" for choice in result["phases"].values()))

    def test_missing_assignments_are_filled_only_from_passing_cases(self):
        self.cfg["sequence"] = {}
        result = role_selection.propose(self.cfg, self.report)
        self.assertEqual(result["phases"]["I1"]["recommended"], "new_local")
        self.assertEqual(result["phases"]["P1"]["recommended"], "current")

    def test_wrong_model_or_unverified_backend_never_ranks(self):
        self.report["profiles"][1]["model"] = "different-variant"
        result = role_selection.propose(self.cfg, self.report)
        self.assertEqual(result["phases"]["I1"]["recommended"], "current")
        self.report["profiles"][0]["metal"]["verified"] = False
        self.assertFalse(role_selection.propose(self.cfg, self.report)["phases"]["I1"]["passing_candidates"])

    def test_load_times_require_unambiguous_matching_evidence(self):
        self.report["profiles"][0]["startup_and_load_seconds"] = 0
        self.report["profiles"][1]["startup_and_load_seconds"] = 42
        result = role_selection.propose(self.cfg, self.report)
        self.assertEqual(result["candidates"]["current"]["startup_and_load_seconds"], 0)
        self.assertEqual(result["candidates"]["new_local"]["startup_and_load_seconds"], 42)
        for change in ("model", "engine", "duplicate", "stale"):
            report = copy.deepcopy(self.report)
            if change in {"model", "engine"}:
                report["profiles"][1][change] = "different"
            elif change == "duplicate":
                report["profiles"].append(copy.deepcopy(report["profiles"][1]))
            else:
                report["evidence_usable"] = False
            with self.subTest(change=change):
                result = role_selection.propose(self.cfg, report)
                self.assertIsNone(result["candidates"]["new_local"]["startup_and_load_seconds"])

    @patch("builtins.input", side_effect=AssertionError("No prompt allowed"))
    def test_noninteractive_never_applies_and_writes_readable_evidence(self, ask):
        result = role_selection.configure(self.cfg, self.local_state(), self.out, interactive=False)
        self.assertIs(result, self.cfg)
        self.assertFalse((self.out / "role-selection.json").exists())
        text = (self.out / "role-results.md").read_text(encoding="utf-8")
        self.assertIn("new_local-model", text)
        self.assertIn("file_type", text)
        self.assertIn("unknown", text)
        self.assertIn("fallback assignments are unchanged", text)

    @patch("builtins.input", return_value="yes")
    def test_confirm_applies_copy_and_preserves_fallbacks(self, ask):
        result = role_selection.configure(self.cfg, self.local_state(), self.out, interactive=True)
        self.assertIsNot(result, self.cfg)
        self.assertEqual(result["sequence"]["I1"], "new_local")
        self.assertEqual(result["fallbacks"], self.cfg["fallbacks"])
        self.assertEqual(self.cfg["sequence"]["I1"], "current")
        self.assertEqual(json.loads((self.out / "role-selection.json").read_text())["state"], "confirmed")

    @patch("builtins.input", return_value="yes")
    def test_confirm_updates_only_active_phases(self, ask):
        self.cfg["cycles"] = 1
        self.cfg["sequence"]["P3"] = "unmeasured"
        before = copy.deepcopy(self.cfg)
        result = role_selection.configure(self.cfg, self.local_state(), self.out, interactive=True)
        self.assertEqual(result["sequence"]["I1"], "new_local")
        for phase in ("I2", "P2", "M2", "P3"):
            self.assertEqual(result["sequence"][phase], before["sequence"][phase])
        self.assertEqual(result["fallbacks"], before["fallbacks"])
        self.assertEqual(self.cfg, before)
        saved = json.loads((self.out / "role-selection.json").read_text())
        self.assertEqual(saved["sequence"], result["sequence"])

    @patch("builtins.input", side_effect=["change", "I1", "unmeasured", "yes"])
    def test_user_can_choose_any_configured_profile(self, ask):
        result = role_selection.configure(self.cfg, self.local_state(), self.out, interactive=True)
        self.assertEqual(result["sequence"]["I1"], "unmeasured")

    def test_keep_or_eof_never_apply_even_after_edit(self):
        for answers in (["keep"], [EOFError()], ["change", "M1", "new_local", EOFError()]):
            with self.subTest(answers=answers), patch("builtins.input", side_effect=answers):
                result = role_selection.configure(self.cfg, self.local_state(), self.out, interactive=True)
                self.assertIs(result, self.cfg)
                self.assertFalse((self.out / "role-selection.json").exists())

    @patch("builtins.input", side_effect=["yes", "keep"])
    def test_empty_configuration_cannot_confirm_unassigned_phases(self, ask):
        self.cfg["sequence"] = {}
        result = role_selection.configure(self.cfg, {}, self.out, interactive=True)
        self.assertIs(result, self.cfg)
        self.assertFalse((self.out / "role-selection.json").exists())

    def test_stale_report_and_shared_missing_roles_remain_unknown(self):
        self.report["profiles"][0]["startup_and_load_seconds"] = 42
        for state in (self.local_state(stale=True), {"state": "shared_reference", "reference": {
                "measurements": [{"coding": {"passed": True}, "json": {"passed": True}}]}}):
            with self.subTest(state=state):
                role_selection.configure(self.cfg, state, self.out, interactive=False)
                proposal = json.loads((self.out / "role-proposal.json").read_text())
                self.assertFalse(proposal["evidence_usable"])
                self.assertEqual(proposal["phases"]["I1"]["recommended"], "current")
                self.assertIsNone(proposal["candidates"]["current"]["startup_and_load_seconds"])

    @patch("calibration.calibration_exchange.find_match")
    def test_shared_role_measurements_require_current_match(self, find_match):
        state = {"state": "shared_reference", "reference": {"path": str(self.out / "shared.json"), "record_id": "record"}}
        row = self.row("new_local", {"investigation": (True, 1)})
        find_match.return_value = {"record_id": "record", "profile_map": {"new_local": "digest"},
                                  "measurements": [{"profile": "digest", "state": "passed", "metal_verified": True,
                                                    "roles": row["roles"]}]}
        role_selection.configure(self.cfg, state, self.out, interactive=False)
        proposal = json.loads((self.out / "role-proposal.json").read_text())
        self.assertEqual(proposal["source"], "shared_reference")
        self.assertEqual(proposal["phases"]["I1"]["recommended"], "new_local")
        self.assertEqual(proposal["candidates"]["new_local"]["roles"]["plan"]["status"], "unknown")
        find_match.return_value = None
        role_selection.configure(self.cfg, state, self.out, interactive=False)
        proposal = json.loads((self.out / "role-proposal.json").read_text())
        self.assertFalse(proposal["evidence_usable"])


if __name__ == "__main__":
    unittest.main()
