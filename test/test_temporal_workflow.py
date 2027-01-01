"""Exercise durable ordering with deterministic Activity responses, without an LLM."""

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from temporalio.exceptions import ActivityError
from smoa_temporal.workflow import SmoaRun


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    def spec(self, cycles=2):
        return {"run_id": "test", "out": "/runs/test", "simulation": True,
                "config": {"cycles": cycles}}

    async def exercise(self, spec, *, failures=None, corrupt=None, crash=None):
        calls = []

        async def execute(name, payload, **options):
            operation, phase = payload["operation"], payload["phase"]
            calls.append((operation, phase))
            self.assertEqual(name, "smoa_operation")
            self.assertEqual(options["retry_policy"].maximum_attempts, 3)
            self.assertEqual(options["activity_id"], operation + ("-" + phase if phase else ""))
            if crash == (operation, phase):
                raise ActivityError("Runtime blocked", scheduled_event_id=1, started_event_id=2,
                                    identity="host", activity_type=name,
                                    activity_id=options["activity_id"], retry_state=None)
            if operation == "check":
                result = {"state": "checks_completed", "phase": phase, "total": 1,
                          "failed": (failures or {}).get(phase, 0), "candidate": "tree-" + phase}
            else:
                result = {"state": {"prepare": "prepared", "phase": "phase_completed",
                                     "finish": "completed"}[operation],
                          "phase": phase, "out": spec["out"]}
            if corrupt == (operation, phase):
                result.pop("candidate", None)
            return result

        run = SmoaRun()
        with patch("smoa_temporal.workflow.workflow.execute_activity", side_effect=execute):
            result = await run.run(spec)
        return result, calls, run.status()

    async def test_failed_intermediate_checks_are_reviewed_and_final_checks_are_mandatory(self):
        result, calls, _ = await self.exercise(self.spec(), failures={"M1": 1})
        self.assertEqual(result["state"], "completed")
        self.assertEqual(calls, [("prepare", None), ("phase", "I1"), ("phase", "P1"),
                                 ("phase", "M1"), ("check", "M1"), ("phase", "I2"),
                                 ("phase", "P2"), ("phase", "M2"), ("check", "M2"),
                                 ("finish", None)])

    async def test_final_failure_never_finalizes(self):
        result, calls, status = await self.exercise(self.spec(1), failures={"M1": 1})
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(calls[-1], ("check", "M1"))
        self.assertNotIn(("finish", None), calls)
        self.assertEqual(status["checks"]["M1"]["failed"], 1)

    async def test_phase_completion_cannot_replace_check_receipt(self):
        result, calls, _ = await self.exercise(self.spec(1), corrupt=("check", "M1"))
        self.assertEqual(result["state"], "blocked")
        self.assertNotIn(("finish", None), calls)

    async def test_ambiguous_maker_error_blocks_without_skipping_to_checks(self):
        result, calls, _ = await self.exercise(self.spec(1), crash=("phase", "M1"))
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(calls[-1], ("phase", "M1"))

    async def test_invalid_cycles_never_start_an_activity(self):
        for invalid in (0, -1, True, 1.5, "2"):
            result, calls, _ = await self.exercise(self.spec(invalid))
            self.assertEqual(result["state"], "blocked")
            self.assertEqual(calls, [])

    async def test_cancellation_propagates_without_success(self):
        run = SmoaRun()
        with patch("smoa_temporal.workflow.workflow.execute_activity",
                   side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await run.run(self.spec())
        self.assertEqual(run.status()["state"], "cancelled")


@unittest.skipUnless(os.environ.get("SMOA_TEMPORAL_TEST_ADDRESS"),
                     "Set SMOA_TEMPORAL_TEST_ADDRESS to run the real-server replay test")
class TemporalRoundTripTests(unittest.IsolatedAsyncioTestCase):
    async def test_worker_death_after_maker_receipt_reuses_it_and_still_runs_all_checks(self):
        """Kill after durable local effects but before Temporal's acknowledgement."""
        await self.restart_scenario(interrupted=False)

    async def test_worker_death_with_unfinished_intent_blocks_until_explicit_recovery(self):
        """A durable intent without a receipt cannot silently become success."""
        await self.restart_scenario(interrupted=True)

    async def restart_scenario(self, *, interrupted):
        from concurrent.futures import ThreadPoolExecutor
        from temporalio.client import Client
        from temporalio.worker import Replayer, Worker
        from smoa_temporal.activities import SmoaActivities
        from smoa_temporal.runtime import make_demo_config, read_md

        # A separate process is required: cancelling an in-process coroutine is
        # not a worker crash. Only this test wrapper injects the exit.
        child = '''
import asyncio, os, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker
from smoa_temporal.activities import SmoaActivities
from smoa_temporal.runtime import write_md
from smoa_temporal.workflow import SmoaRun
runner = SmoaActivities(Path(sys.argv[3]))
@activity.defn(name="smoa_operation")
def crash_after_receipt(payload: dict) -> dict:
    if sys.argv[4] == "interrupt" and payload["operation"] == "phase" and payload["phase"] == "M1":
        write_md(Path(payload["spec"]["out"]) / "PENDING.md",
                 {"operation": "phase-M1", "launching": False, "groups": []})
        os._exit(73)
    result = runner.execute(payload)
    if payload["operation"] == "phase" and payload["phase"] == "M1":
        os._exit(73)
    return result
async def main():
    client = await Client.connect(sys.argv[1])
    with ThreadPoolExecutor(max_workers=1) as pool:
        async with Worker(client, task_queue=sys.argv[2], workflows=[SmoaRun],
                          activities=[crash_after_receipt], activity_executor=pool,
                          max_concurrent_activities=1, disable_eager_activity_execution=True):
            await asyncio.Event().wait()
asyncio.run(main())
'''
        address = os.environ["SMOA_TEMPORAL_TEST_ADDRESS"]
        client = await Client.connect(address)
        queue = "smoa-crash-" + uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix="smoa-crash-") as temporary:
            root = Path(temporary)
            out = root / "run"
            spec = {"run_id": queue, "out": str(out), "simulation": True,
                    "config": make_demo_config(out), "activity_timeout_seconds": 80,
                    "heartbeat_timeout_seconds": 3}
            lock_env = {"SMOA_LOCK_DIR": str(root / "locks")}
            with (root / "worker.log").open("w+") as log, patch.dict(os.environ, lock_env):
                process = await asyncio.create_subprocess_exec(
                    sys.executable, "-B", "-c", child, address, queue, str(root),
                    "interrupt" if interrupted else "ack-loss",
                    cwd=Path(__file__).resolve().parents[1], stdout=log, stderr=log,
                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                )
                try:
                    handle = await client.start_workflow(SmoaRun.run, spec, id=queue, task_queue=queue)
                    code = await asyncio.wait_for(process.wait(), 60)
                    log.seek(0)
                    self.assertEqual(code, 73, log.read())
                    before = read_md(out / "CURRENT.md")
                    self.assertEqual(before["records"][-1]["key"], "phase-P1" if interrupted else "phase-M1")
                    if interrupted:
                        code, response = await self.recover_cli(out, address, queue)
                        self.assertEqual(code, 1, response)
                        self.assertIn("still running", response)
                        self.assertTrue((out / "PENDING.md").exists())
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        async with Worker(
                            client, task_queue=queue, workflows=[SmoaRun],
                            activities=[SmoaActivities(root).execute], activity_executor=pool,
                            max_concurrent_activities=1, disable_eager_activity_execution=True,
                        ):
                            result = await asyncio.wait_for(handle.result(), 60)
                            if interrupted:
                                self.assertEqual(result["state"], "blocked")
                                self.assertEqual(result["phase"], "M1")
                                self.assertEqual(read_md(out / "CURRENT.md")["records"], before["records"])
                                code, response = await self.recover_cli(out, address, queue)
                                self.assertEqual(code, 0, response)
                                recovered = json.loads(response)
                                handle = client.get_workflow_handle(recovered["id"])
                                self.assertTrue(recovered["id"].startswith(queue + "-recovery-"))
                                result = await asyncio.wait_for(handle.result(), 60)
                    history = await handle.fetch_history()
                finally:
                    if process.returncode is None:
                        process.terminate()
                        await process.wait()
            self.assertEqual(result["state"], "completed")
            records = read_md(out / "CURRENT.md")["records"]
            self.assertEqual([r["key"] for r in records], [
                "prepare", "phase-I1", "phase-P1", "phase-M1", "check-M1",
                "phase-I2", "phase-P2", "phase-M2", "check-M2", "finish",
            ])
            self.assertEqual(records[4]["result"]["failed"], 1)
            self.assertEqual(records[8]["result"]["failed"], 0)
            self.assertEqual(len(list((out / "attempts").glob("phase-M1-*"))), 1)
            await Replayer(workflows=[SmoaRun]).replay_workflow(history)

    async def recover_cli(self, out, address, queue):
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-B", "-m", "smoa_temporal", "recover", str(out),
            "--address", address, "--task-queue", queue, "--from-id", queue,
            "--acknowledge-side-effects", stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT, cwd=Path(__file__).resolve().parents[1],
        )
        result, _ = await asyncio.wait_for(process.communicate(), 30)
        return process.returncode, result.decode()

    async def test_real_history_preserves_check_gate_and_replays(self):
        from temporalio import activity
        from temporalio.client import Client
        from temporalio.worker import Replayer, Worker

        calls = []

        @activity.defn(name="smoa_operation")
        async def fake_operation(payload: dict) -> dict:
            operation, phase = payload["operation"], payload["phase"]
            calls.append((operation, phase))
            if operation == "check":
                return {"state": "checks_completed", "phase": phase, "total": 1,
                        "failed": 1, "candidate": "tree-" + phase}
            return {"state": {"prepare": "prepared", "phase": "phase_completed",
                              "finish": "completed"}[operation], "phase": phase}

        client = await Client.connect(os.environ["SMOA_TEMPORAL_TEST_ADDRESS"])
        queue = "smoa-test-" + uuid.uuid4().hex
        async with Worker(client, task_queue=queue, workflows=[SmoaRun], activities=[fake_operation]):
            handle = await client.start_workflow(
                SmoaRun.run, {"run_id": queue, "out": "/runs/test", "config": {"cycles": 1}},
                id=queue, task_queue=queue,
            )
            result = await asyncio.wait_for(handle.result(), 30)
            history = await handle.fetch_history()
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(calls[-1], ("check", "M1"))
        self.assertNotIn(("finish", None), calls)
        await Replayer(workflows=[SmoaRun]).replay_workflow(history)


if __name__ == "__main__":
    unittest.main()
