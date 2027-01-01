"""Real local effects and durable gates; no inference model is needed."""
import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from smoa_temporal import engine, runtime as rt


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "run"
        self.env = patch.dict(os.environ, {"SMOA_LOCK_DIR": str(self.root / "locks")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.spec = {"run_id": "test", "out": str(self.out), "simulation": True,
                     "config": rt.make_demo_config(self.out)}

    def op(self, key):
        operation, _, phase = key.partition("-")
        return rt.execute_operation(self.spec, operation, phase or None, root=self.root)

    def through(self, last):
        for key in rt.schedule(self.spec["config"]):
            result = self.op(key)
            if key == last:
                return result

    def test_all_checks_run_including_fresh_final_verification(self):
        counter = self.root / "checks-called"
        self.spec["config"]["checks"].append([
            sys.executable, "-c",
            f"from pathlib import Path; p=Path({str(counter)!r}); p.open('a').write('check\\n')",
        ])
        result = self.through("finish")
        self.assertEqual("completed", result["state"])
        self.assertEqual(3, len(counter.read_text().splitlines()))
        self.assertIn("FAIL CSV", (self.out / "M1.checks").read_text())
        self.assertNotIn("FAIL", (self.out / "final.checks").read_text())

    def test_redelivery_uses_durable_receipt_without_repeating_side_effect(self):
        expected = self.through("finish")
        with patch.object(engine, "launch", side_effect=AssertionError("effect repeated")):
            for key in rt.schedule(self.spec["config"]):
                result = self.op(key)
        self.assertEqual(expected, result)

    def test_cannot_skip_phase_or_check_even_by_calling_finish_directly(self):
        self.op("prepare")
        for key in ("phase-M1", "check-M1", "finish"):
            with self.assertRaisesRegex(RuntimeError, "Required"):
                self.op(key)
        self.through("phase-M1")
        with self.assertRaisesRegex(RuntimeError, "Required"):
            self.op("phase-I2")

    def test_failed_final_check_cannot_be_finished(self):
        self.spec["config"] = rt.make_demo_config(self.out, 1)
        result = self.through("check-M1")
        self.assertEqual(1, result["failed"])
        with self.assertRaisesRegex(RuntimeError, "Final checks"):
            self.op("finish")
        self.assertNotIn("finish", [r["key"] for r in rt.read_md(self.out / "CURRENT.md")["records"]])

    def test_final_verification_failure_never_commits_completion(self):
        flag = self.root / "flag"
        flag.touch()
        self.spec["config"]["checks"].append([
            sys.executable, "-c", f"from pathlib import Path; raise SystemExit(not Path({str(flag)!r}).exists())",
        ])
        self.through("check-M2")
        flag.unlink()
        with self.assertRaisesRegex(RuntimeError, "Final verification failed"):
            self.op("finish")
        self.assertTrue((self.out / "PENDING.md").exists())

    def test_changed_candidate_invalidates_success(self):
        self.through("finish")
        (self.out / "repo/mapper.py").write_text("changed after checks\n")
        with self.assertRaisesRegex(RuntimeError, "Candidate changed"):
            self.op("finish")

    def test_missing_check_artifact_invalidates_success(self):
        self.through("check-M2")
        (self.out / "M2.checks").unlink()
        with self.assertRaisesRegex(RuntimeError, "artifact"):
            self.op("finish")

    def test_changed_configuration_cannot_reuse_run(self):
        self.op("prepare")
        self.spec["config"]["checks"] = [[sys.executable, "-c", "pass"]]
        with self.assertRaisesRegex(RuntimeError, "configuration differs"):
            self.op("prepare")

    def test_unknown_maker_effect_blocks_until_acknowledged_recovery(self):
        self.through("phase-P1")
        def partial(*args, **kwargs):
            (self.out / "repo/partial.txt").write_text("preserve me")
            raise RuntimeError("crash after effect before receipt")
        with patch.object(engine, "agent_result", side_effect=partial):
            with self.assertRaisesRegex(RuntimeError, "crash"):
                self.op("phase-M1")
        with self.assertRaises(RuntimeError):
            self.op("phase-M1")
        recovered = rt.recover_spec(self.out, self.root)
        self.assertEqual(self.spec, recovered)
        self.op("phase-M1")
        self.assertEqual("preserve me", (self.out / "repo/partial.txt").read_text())

    def test_worker_root_boundary_and_empty_checks_rejected_before_clone(self):
        self.spec["out"] = str(self.root.parent / "outside")
        with self.assertRaisesRegex(ValueError, "worker's root"):
            self.op("prepare")
        self.spec["out"] = str(self.out)
        self.spec["config"]["checks"] = []
        with self.assertRaisesRegex(ValueError, "check argv"):
            self.op("prepare")
        self.assertFalse((self.out / "repo").exists())

    def test_atomic_receipt_failure_never_acknowledges_phase(self):
        self.through("phase-P1")
        original = rt.write_md
        def fail_current(path, value):
            if path.name == "CURRENT.md":
                raise OSError("disk failure before receipt publication")
            original(path, value)
        with patch.object(rt, "write_md", side_effect=fail_current):
            with self.assertRaises(OSError):
                self.op("phase-M1")
        self.assertEqual("phase-P1", rt.read_md(self.out / "CURRENT.md")["records"][-1]["key"])
        self.assertTrue((self.out / "PENDING.md").exists())

    def test_output_inside_source_rejected_without_writing_source(self):
        source = self.root / "source"
        source.mkdir()
        self.spec.update(simulation=False, out=str(source / "run"))
        self.spec["config"]["repository"] = str(source)
        with self.assertRaisesRegex(ValueError, "outside the source"):
            self.op("prepare")
        self.assertEqual([], list(source.iterdir()))


if __name__ == "__main__":
    unittest.main()
