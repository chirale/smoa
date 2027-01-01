"""Durable IPM order. Files, inference and checks belong to Activities."""

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError


@workflow.defn
class SmoaRun:
    def __init__(self):
        self.progress = {"state": "pending", "operation": None, "phase": None, "checks": {}}

    @workflow.query
    def status(self) -> dict:
        return self.progress

    async def operation(self, spec: dict, operation: str, phase: str | None = None) -> dict:
        self.progress.update(state="running", operation=operation, phase=phase)
        timeout = spec.get("activity_timeout_seconds", 7200)
        heartbeat = spec.get("heartbeat_timeout_seconds", 30)
        result = await workflow.execute_activity(
            "smoa_operation",
            {"spec": spec, "operation": operation, "phase": phase},
            result_type=dict,
            activity_id=operation + ("-" + phase if phase else ""),
            start_to_close_timeout=timedelta(seconds=timeout),
            schedule_to_close_timeout=timedelta(seconds=3 * timeout + 60),
            heartbeat_timeout=timedelta(seconds=min(timeout, heartbeat)),
            retry_policy=RetryPolicy(
                initial_interval=timedelta(seconds=5),
                maximum_interval=timedelta(seconds=30),
                maximum_attempts=3,
            ),
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
        )
        expected = {"prepare": "prepared", "phase": "phase_completed",
                    "check": "checks_completed", "finish": "completed"}[operation]
        if not isinstance(result, dict) or result.get("state") != expected:
            raise ValueError(f"Invalid {operation} receipt")
        if phase is not None and result.get("phase") != phase:
            raise ValueError(f"Receipt does not belong to {phase}")
        return result

    @workflow.run
    async def run(self, spec: dict) -> dict:
        try:
            if not isinstance(spec, dict) or not isinstance(spec.get("config"), dict):
                raise ValueError("A run specification with config is required")
            cycles = spec["config"].get("cycles", 2)
            if type(cycles) is not int or cycles < 1:
                raise ValueError("cycles must be a positive integer")
            for key, default in (("activity_timeout_seconds", 7200),
                                 ("heartbeat_timeout_seconds", 30)):
                value = spec.get(key, default)
                if type(value) is not int or not 1 <= value <= 86400:
                    raise ValueError(f"{key} must be an integer from 1 to 86400")
            await self.operation(spec, "prepare")
            for cycle in range(1, cycles + 1):
                for role in "IPM":
                    await self.operation(spec, "phase", f"{role}{cycle}")
                phase = f"M{cycle}"
                checks = await self.operation(spec, "check", phase)
                failed, total = checks.get("failed"), checks.get("total")
                if (type(failed) is not int or type(total) is not int or total < 1
                        or not 0 <= failed <= total or not checks.get("candidate")):
                    raise ValueError("Incomplete check receipt")
                self.progress["checks"][phase] = checks
                if cycle == cycles and failed:
                    self.progress.update(state="blocked", reason="Final checks failed")
                    return dict(self.progress, out=spec.get("out"))
            # The runtime independently verifies every operation and the final candidate.
            result = await self.operation(spec, "finish")
            self.progress.update(result)
            return result
        except asyncio.CancelledError:
            self.progress["state"] = "cancelled"
            raise
        except (ActivityError, ValueError) as exc:
            cause = exc.cause if isinstance(exc, ActivityError) and exc.cause else exc
            self.progress.update(state="blocked", reason=str(cause))
            return dict(self.progress, out=spec.get("out") if isinstance(spec, dict) else None)
