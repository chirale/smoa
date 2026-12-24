"""Configurable IPM cycles, fresh review inputs, and final acceptance checks."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import method

if os.name == "posix":
    import smoa


class PhaseTest(unittest.TestCase):
    def test_counts_and_multi_digit_phases(self):
        self.assertEqual(method.phases(1), ("I1", "P1", "M1"))
        self.assertEqual(method.phases(12)[-3:], ("I12", "P12", "M12"))
        self.assertEqual(method.needs("I12"), ())
        self.assertEqual(method.needs("P12"), ("I12",))
        self.assertEqual(method.needs("M12"), ("P12",))
        self.assertIn("M11's diff", method.instruction("I12"))
        self.assertIn("justified by I12", method.instruction("P12"))

    def test_invalid_counts_and_phases(self):
        for value in (0, -1, True, 2.0, "2", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                method.phases(value)
        for phase in ("I0", "I01", "X2", "M-1", "P1.5", "I", None):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                method.split_phase(phase)


@unittest.skipUnless(os.name == "posix", "Requires the POSIX supervisor")
class CycleConfigTest(unittest.TestCase):
    def config(self, cycles=2):
        return {"cycles": cycles, "profiles": {"first": {}, "review": {}, "backup": {}},
                "sequence": {f"{r}{n}": "first" if n == 1 else "review"
                             for n in (1, 2) for r in "IPM"},
                "fallbacks": {"M2": "backup"}}

    def test_defaults_and_reuse_with_overrides(self):
        cfg = self.config(4)
        cfg["sequence"]["P3"] = "first"
        cfg["fallbacks"]["M3"] = "first"
        actual = smoa.cycle_config(cfg)
        self.assertEqual(list(actual["sequence"]), list(method.phases(4)))
        self.assertEqual(actual["sequence"]["I3"], "review")
        self.assertEqual(actual["sequence"]["P3"], "first")
        self.assertEqual(actual["sequence"]["M4"], "review")
        self.assertEqual(actual["fallbacks"], {"M2": "backup", "M3": "first", "M4": "backup"})
        self.assertNotIn("I3", cfg["sequence"])
        cfg = self.config()
        del cfg["cycles"]
        self.assertEqual(smoa.cycle_config(cfg)["cycles"], 2)

    def test_one_cycle_accepts_legacy_and_minimal_assignments(self):
        cfg = self.config(1)
        actual = smoa.cycle_config(cfg)
        self.assertEqual(list(actual["sequence"]), ["I1", "P1", "M1"])
        self.assertEqual(actual["fallbacks"], {})
        cfg["sequence"] = actual["sequence"]
        cfg.pop("fallbacks")
        self.assertEqual(smoa.cycle_config(cfg)["sequence"], actual["sequence"])

    def test_rejects_missing_or_unknown_phases(self):
        for key in ("I0", "X3", "P-10", "I01"):
            cfg = self.config()
            cfg["sequence"][key] = "review"
            with self.subTest(key=key), self.assertRaises(ValueError):
                smoa.cycle_config(cfg)
        cfg = self.config(3)
        del cfg["sequence"]["P2"]
        with self.assertRaisesRegex(ValueError, "P2"):
            smoa.cycle_config(cfg)
        cfg = self.config(1)
        cfg["review_second"] = True
        with self.assertRaisesRegex(ValueError, "at least two"):
            smoa.cycle_config(cfg)

    def test_lower_cycle_override_preserves_inactive_assignments(self):
        cfg = self.config(3)
        cfg["sequence"]["P3"] = "backup"
        cfg["fallbacks"]["M3"] = "first"
        cfg["cycles"] = smoa.choose_cycles(cfg, 1)
        actual = smoa.cycle_config(cfg)
        self.assertEqual(list(actual["sequence"]), ["I1", "P1", "M1"])
        self.assertEqual(actual["fallbacks"], {})
        self.assertEqual(cfg["sequence"]["P3"], "backup")
        self.assertEqual(cfg["fallbacks"]["M3"], "first")

    def test_menu_and_noninteractive_precedence(self):
        with patch("builtins.input", side_effect=AssertionError("Unexpected prompt")):
            self.assertEqual(smoa.choose_cycles({}), 2)
            self.assertEqual(smoa.choose_cycles({"cycles": 3}), 3)
            self.assertEqual(smoa.choose_cycles({"cycles": 3}, 1, interactive=True), 1)
            with self.assertRaises(ValueError):
                smoa.choose_cycles({"cycles": True}, interactive=True)
        with patch("builtins.input", return_value="1") as ask:
            self.assertEqual(smoa.choose_cycles({"cycles": 2}, interactive=True), 1)
            ask.assert_called_once()
        with patch("builtins.input", return_value="") as ask:
            self.assertEqual(smoa.choose_cycles({"cycles": 3}, interactive=True), 3)
            self.assertIn("Enter: 3", ask.call_args.args[0])
        with patch("builtins.input", side_effect=["type", "12"]):
            self.assertEqual(smoa.choose_cycles({}, interactive=True), 12)
        with patch("builtins.input", return_value=""):
            self.assertEqual(smoa.choose_cycles({}, interactive=True), 2)
        with patch("builtins.input", side_effect=["0", "1"]), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(smoa.choose_cycles({}, interactive=True), 1)

    def test_review_uses_previous_evidence_without_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            for suffix in ("diff", "untracked", "checks"):
                (out/f"M11.{suffix}").write_text(f"CURRENT-EVIDENCE-{suffix}")
                (out/f"M1.{suffix}").write_text("STALE-EVIDENCE")
            plan = smoa.report_path(out, "P11")
            plan.parent.mkdir()
            plan.write_text("PREVIOUS-PLAN")
            prompt, _ = smoa.request(out, "I12", "Original request")
            self.assertIn("CURRENT-EVIDENCE-checks", prompt)
            self.assertIn("M11.diff", prompt)
            self.assertNotIn("STALE-EVIDENCE", prompt)
            self.assertNotIn("PREVIOUS-PLAN", prompt)
            self.assertEqual(smoa.report_path(out, "M12"), out/"cycle-12"/"maker.md")


@unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
class CycleRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                                     "PYTHONDONTWRITEBYTECODE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def run_demo(self, cfg):
        with contextlib.redirect_stdout(io.StringIO()):
            smoa.run(cfg, self.out, "demo")

    def status(self):
        return json.loads((self.out/"status.json").read_text())

    def test_one_cycle_failure_blocks_commit(self):
        cfg = smoa.demo_config(self.out)
        cfg["cycles"] = 1
        with self.assertRaisesRegex(RuntimeError, "Final checks failed"):
            self.run_demo(cfg)
        self.assertEqual(self.status()["state"], "blocked")
        self.assertNotIn("commit", self.status())
        self.assertFalse((self.out/"cycle-2").exists())

    def test_one_cycle_success(self):
        cfg = smoa.demo_config(self.out)
        cfg["cycles"] = 1
        # A task limited to JSON is solved by the first Maker in this fixture.
        cfg["checks"] = [[smoa.sys.executable, "-B", "-c",
                          "import runpy; m=runpy.run_path('mapper.py'); "
                          "assert m['export_json']({'duration':0}) == {'duration':0}; "
                          "assert m['export_json']({'duration':None}) == {}"]]
        self.run_demo(cfg)
        self.assertEqual(self.status()["completed"], ["I1", "P1", "M1"])
        self.assertEqual(self.status()["cycles"], 1)
        self.assertIn("commit", self.status())

    def test_three_cycles_finish_and_preserve_source(self):
        cfg = smoa.demo_config(self.out)
        cfg["cycles"] = 3
        self.run_demo(cfg)
        self.assertEqual(self.status()["completed"], list(method.phases(3)))
        self.assertEqual(self.status()["cycles"], 3)
        self.assertEqual((self.out/"M2.diff").read_text(), (self.out/"M3.diff").read_text())
        self.assertEqual((self.out/"M3.checks").read_text().count("OK "), 6)
        self.assertIn("commit", self.status())


if __name__ == "__main__":
    unittest.main()
