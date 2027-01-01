"""Independent acceptance regressions for local Temporal effects, without an SDK or LLM.

The fake agent returns only valid reports; Git, check commands, durable receipts,
and process handling remain real. Tests deliberately require rejection of unsafe
results instead of blessing the current implementation.
"""
from __future__ import annotations

import contextlib
import copy
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from smoa_temporal import engine, runtime
import method


@contextlib.contextmanager
def fake_service(*args, **kwargs):
    yield None


def fake_agent(cfg, repo, profile, phase, *args, **kwargs):
    return "\n\n".join("## " + label + "\n\nOffline evidence." for label in method.ROLES[phase[0]])


class TemporalSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="smoa-temporal-safety-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / "run"
        self.env = patch.dict(os.environ, {
            "SMOA_LOCK_DIR": str(self.root / "locks"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        config = runtime.make_demo_config(self.out, cycles=1)
        config["checks"] = [[sys.executable, "-B", "-c", "print('acceptance ran')"]]
        self.spec = {"run_id": "safety", "out": str(self.out), "simulation": True, "config": config}

    def prepare_to_maker(self, spec=None):
        spec = spec or self.spec
        runtime.execute_operation(spec, "prepare", root=self.root)
        with patch.object(engine, "service", fake_service), patch.object(engine, "agent_result", fake_agent):
            for phase in ("I1", "P1", "M1"):
                runtime.execute_operation(spec, "phase", phase, root=self.root)

    def records(self):
        return runtime.read_md(self.out / "CURRENT.md")["records"]

    def test_completed_phases_cannot_skip_checks(self):
        self.prepare_to_maker()
        with self.assertRaises(RuntimeError):
            runtime.execute_operation(self.spec, "finish", root=self.root)
        self.assertNotIn("finish", [row["key"] for row in self.records()])

    def test_finish_runs_new_checks_even_when_prior_receipt_passed(self):
        counter = self.root / "check-count"
        code = ("from pathlib import Path; import sys; "
                f"p=Path({str(counter)!r}); n=int(p.read_text())+1 if p.exists() else 1; "
                "p.write_text(str(n)); print('invocation',n); sys.exit(0 if n == 1 else 1)")
        self.spec["config"]["checks"] = [[sys.executable, "-B", "-c", code]]
        self.prepare_to_maker()
        first = runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        self.assertEqual(first["failed"], 0)
        with self.assertRaisesRegex(RuntimeError, "Final verification failed"):
            runtime.execute_operation(self.spec, "finish", root=self.root)
        self.assertEqual(counter.read_text(), "2")
        self.assertNotIn("finish", [row["key"] for row in self.records()])
        self.assertTrue((self.out / "PENDING.md").is_file())

    def test_failed_checks_cannot_finalize(self):
        self.spec["config"]["checks"] = [[sys.executable, "-B", "-c", "raise SystemExit(1)"]]
        self.prepare_to_maker()
        result = runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        self.assertEqual(result["failed"], 1)
        with self.assertRaisesRegex(RuntimeError, "Final checks"):
            runtime.execute_operation(self.spec, "finish", root=self.root)
        self.assertNotIn("finish", [row["key"] for row in self.records()])

    def test_zero_exit_with_tracked_binary_mutation_is_rejected(self):
        self.prepare_to_maker()
        repo = self.out / "repo"
        state = runtime.read_md(self.out / "CURRENT.md")
        (repo / "mapper.py").write_bytes(b"old\x00binary\xff")
        engine.git(repo, "add", "mapper.py")
        engine.git(repo, "-c", "user.name=Probe", "-c", "user.email=probe@example.invalid", "commit", "-qm", "binary fixture")
        base = engine.git(repo, "rev-parse", "HEAD").strip()
        cfg = copy.deepcopy(state["config"])
        cfg["checks"] = [[sys.executable, "-B", "-c", "from pathlib import Path; Path('mapper.py').write_bytes(b'new\\x00binary\\xff')"]]
        with runtime.leases(self.out) as fds, runtime.Owner(self.out, "probe-check", fds, None) as owner:
            with self.assertRaisesRegex(RuntimeError, "modified working files"):
                runtime.check_commands(cfg, repo, self.out, "M1", base, "binary", owner)

    def test_zero_exit_with_index_only_mutation_is_rejected(self):
        code = ("import subprocess; "
                "oid=subprocess.check_output(['git','hash-object','-w','--stdin'],input=b'index-only change\\n').decode().strip(); "
                "subprocess.check_call(['git','update-index','--cacheinfo','100644',oid,'mapper.py'])")
        self.spec["config"]["checks"] = [[sys.executable, "-B", "-c", code]]
        self.prepare_to_maker()
        with self.assertRaisesRegex(RuntimeError, "modified working files"):
            runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        self.assertNotIn("check-M1", [row["key"] for row in self.records()])

    def test_changed_accepted_artifact_blocks_reexecution_and_success(self):
        self.prepare_to_maker()
        report = self.out / "cycle-1/maker.md"
        report.write_text(report.read_text() + "\nChanged after acceptance.\n")
        with self.assertRaisesRegex(RuntimeError, "Artifact changed"):
            runtime.execute_operation(self.spec, "check", "M1", root=self.root)

    def test_pending_unknown_operation_cannot_skip_to_next_check(self):
        self.prepare_to_maker()
        runtime.write_md(self.out / "PENDING.md", {"operation": "phase-M1", "launching": True, "groups": []})
        with self.assertRaisesRegex(RuntimeError, "Interrupted operation"):
            runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        with self.assertRaisesRegex(RuntimeError, "ownership is uncertain"):
            runtime.recover_spec(self.out, root=self.root)

    def test_empty_missing_null_and_wrong_type_checks_rejected_before_clone(self):
        for value in (None, [], {}, "python -m unittest", [None], [[]], [[""]]):
            with self.subTest(value=value):
                spec = copy.deepcopy(self.spec)
                spec["config"]["checks"] = value
                with self.assertRaises((ValueError, RuntimeError)):
                    runtime.execute_operation(spec, "prepare", root=self.root)
                self.assertFalse((self.out / "repo").exists())
        spec = copy.deepcopy(self.spec)
        del spec["config"]["checks"]
        with self.assertRaises((ValueError, RuntimeError)):
            runtime.execute_operation(spec, "prepare", root=self.root)
        self.assertFalse((self.out / "repo").exists())

    def test_duplicate_json_keys_in_receipt_are_rejected(self):
        self.out.mkdir()
        path = self.out / "CURRENT.md"
        path.write_text('# SMoA Temporal receipt · v1\n\n```json\n{"schema":0,"schema":1}\n```\n')
        with self.assertRaises((ValueError, RuntimeError)):
            runtime.read_md(path)

    def test_nonfinite_json_receipt_is_rejected(self):
        self.out.mkdir()
        path = self.out / "CURRENT.md"
        path.write_text('# SMoA Temporal receipt · v1\n\n```json\n{"schema":1,"generation":NaN}\n```\n')
        with self.assertRaises((ValueError, RuntimeError)):
            runtime.read_md(path)

    def test_completed_duplicate_does_not_run_checks_again(self):
        self.prepare_to_maker()
        runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        expected = runtime.execute_operation(self.spec, "finish", root=self.root)
        with patch.object(engine, "job", side_effect=AssertionError("Duplicate finish ran a command")):
            self.assertEqual(runtime.execute_operation(self.spec, "finish", root=self.root), expected)

    def test_finish_rejects_candidate_changed_after_checks_before_receipt(self):
        self.prepare_to_maker()
        runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        sync = runtime.sync_candidate

        def concurrent_edit(repo):
            sync(repo)
            path = repo / "mapper.py"
            path.write_text(path.read_text() + "\n# Concurrent editor after final checks\n")

        with patch.object(runtime, "sync_candidate", side_effect=concurrent_edit):
            with self.assertRaises(RuntimeError):
                runtime.execute_operation(self.spec, "finish", root=self.root)
        self.assertNotIn("finish", [row["key"] for row in self.records()])

    def test_interrupted_maker_recovery_repeated_after_durable_write_is_idempotent(self):
        runtime.execute_operation(self.spec, "prepare", root=self.root)
        with patch.object(engine, "service", fake_service), patch.object(engine, "agent_result", fake_agent):
            for phase in ("I1", "P1"):
                runtime.execute_operation(self.spec, "phase", phase, root=self.root)

        def partial_maker(cfg, repo, profile, phase, *args, **kwargs):
            path = repo / "mapper.py"
            path.write_text(path.read_text() + "\n# Partial work preserved\n")
            raise RuntimeError("Injected worker interruption")

        with patch.object(engine, "service", fake_service), patch.object(engine, "agent_result", partial_maker):
            with self.assertRaisesRegex(RuntimeError, "Injected"):
                runtime.execute_operation(self.spec, "phase", "M1", root=self.root)
        previous_keys = [row["key"] for row in self.records()]
        writer = runtime.write_md

        def fail_after_current(path, payload):
            writer(path, payload)
            if path.name == "CURRENT.md":
                raise RuntimeError("Crash after durable recovery state")

        with patch.object(runtime, "write_md", side_effect=fail_after_current):
            with self.assertRaisesRegex(RuntimeError, "Crash after durable"):
                runtime.recover_spec(self.out, root=self.root)
        self.assertTrue((self.out / "PENDING.md").exists())
        accepted = runtime.read_md(self.out / "CURRENT.md")["candidate"]
        self.assertEqual(runtime.recover_spec(self.out, root=self.root), self.spec)
        self.assertEqual(runtime.recover_spec(self.out, root=self.root), self.spec)
        self.assertFalse((self.out / "PENDING.md").exists())
        self.assertEqual([row["key"] for row in self.records()], previous_keys)
        self.assertEqual(runtime.read_md(self.out / "CURRENT.md")["candidate"], accepted)
        self.assertEqual((self.out / "repo/mapper.py").read_text().count("# Partial work preserved"), 1)

    def test_living_recorded_process_blocks_recovery_without_killing_it(self):
        self.prepare_to_maker()
        proc = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(30)"],
                                start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            runtime.write_md(self.out / "PENDING.md", {"operation": "check-M1", "launching": False,
                                                        "groups": [proc.pid]})
            with self.assertRaisesRegex(RuntimeError, "process group is still present"):
                runtime.recover_spec(self.out, root=self.root)
            self.assertIsNone(proc.poll(), "Recovery killed a process based only on recorded PID")
            self.assertTrue((self.out / "PENDING.md").exists())
        finally:
            proc.terminate()
            proc.wait(timeout=5)

    def test_cached_completed_receipt_without_final_checks_is_rejected(self):
        self.prepare_to_maker()
        runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        runtime.execute_operation(self.spec, "finish", root=self.root)
        state = runtime.read_md(self.out / "CURRENT.md")
        del state["records"][-1]["result"]["checks"]
        runtime.write_md(self.out / "CURRENT.md", state)
        with self.assertRaises((ValueError, RuntimeError)):
            runtime.execute_operation(self.spec, "finish", root=self.root)

    def test_bound_config_cannot_diverge_from_immutable_run_manifest(self):
        self.prepare_to_maker()
        runtime.execute_operation(self.spec, "check", "M1", root=self.root)
        state = runtime.read_md(self.out / "CURRENT.md")
        state["config"]["checks"] = [[sys.executable, "-B", "-c", "print('replacement check')"]]
        runtime.write_md(self.out / "CURRENT.md", state)
        with self.assertRaises((ValueError, RuntimeError)):
            runtime.execute_operation(self.spec, "finish", root=self.root)

    def test_same_host_lease_cannot_be_acquired_by_second_run(self):
        with runtime.leases(self.out):
            with self.assertRaisesRegex(RuntimeError, "lease is held"):
                with runtime.leases(self.root / "second-run"):
                    self.fail("Second owner acquired host lease")


if __name__ == "__main__":
    unittest.main()
