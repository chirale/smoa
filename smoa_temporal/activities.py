"""Host-bound adapter; runtime receipts reconcile redeliveries before mutation."""

import contextvars
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError


class SmoaActivities:
    def __init__(self, root: Path):
        self.root = root.resolve()

    @activity.defn(name="smoa_operation")
    def execute(self, payload: dict) -> dict:
        from .runtime import execute_operation

        context = contextvars.copy_context()

        def heartbeat(*details):
            # Runtime watchdog threads need the Activity's SDK context too.
            context.copy().run(activity.heartbeat, *details)
            if context.copy().run(activity.is_cancelled):
                raise RuntimeError("Activity cancellation requested; stop this operation")

        try:
            if not isinstance(payload, dict):
                raise ValueError("Invalid operation payload")
            operation = payload.get("operation")
            if operation not in ("prepare", "phase", "check", "finish"):
                raise ValueError("Unknown operation")
            spec = payload.get("spec")
            if not isinstance(spec, dict):
                raise ValueError("Invalid run specification")
            heartbeat({"operation": operation, "phase": payload.get("phase")})
            return execute_operation(spec, operation, payload.get("phase"),
                                     heartbeat=heartbeat, root=self.root)
        except (ValueError, RuntimeError) as exc:
            # The runtime has already reconciled/cleaned up. An ambiguous Maker
            # must block, not be executed again by a generic retry policy.
            raise ApplicationError(str(exc), type="SmoaBlocked", non_retryable=True) from exc
