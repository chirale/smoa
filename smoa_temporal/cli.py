"""Small CLI for host workers and durable run handles."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import signal
import sys
import uuid


def positive(value):
    number = int(value)
    if not 1 <= number <= 86400:
        raise argparse.ArgumentTypeError("must be between 1 and 86400")
    return number


def parser():
    root = argparse.ArgumentParser(description="SMoA · Temporal orchestration experiment")
    commands = root.add_subparsers(dest="command", required=True)
    inventory = commands.add_parser("inventory", help="Read the existing Filegnos index")
    inventory.add_argument("--json", action="store_true")
    inventory.add_argument("--summary", action="store_true")
    for name in ("worker", "run", "recover", "status", "wait", "cancel"):
        command = commands.add_parser(name)
        command.add_argument("--address", default="localhost:7233")
        command.add_argument("--namespace", default="default")
        if name in ("worker", "run", "recover"):
            command.add_argument("--task-queue", required=True,
                                 help="Queue dedicated to this host and run root")
        if name == "worker":
            command.add_argument("--root", type=Path, required=True,
                                 help="Only run outputs beneath this directory are allowed")
        elif name == "run":
            command.add_argument("config", type=Path, nargs="?")
            command.add_argument("--out", type=Path, required=True)
            command.add_argument("--id", required=True, help="Unique durable Workflow ID")
            command.add_argument("--demo", action="store_true", help="Simulated inference")
            command.add_argument("--cycles", type=positive)
            command.add_argument("--prompt-file", type=Path)
            command.add_argument("--wait", action="store_true")
            command.add_argument("--activity-timeout", type=positive, default=7200)
            command.add_argument("--heartbeat-timeout", type=positive, default=30)
        elif name == "recover":
            command.add_argument("run_dir", type=Path)
            command.add_argument("--root", type=Path)
            command.add_argument("--from-id", required=True,
                                 help="Previous Workflow ID; it must no longer be running")
            command.add_argument("--acknowledge-side-effects", action="store_true", required=True,
                                 help="Allow explicit reconciliation of an interrupted operation")
            command.add_argument("--wait", action="store_true")
        else:
            command.add_argument("id", help="Workflow ID returned when the run started")
    return root


def output(value):
    print(json.dumps(value, indent=2, ensure_ascii=False), flush=True)


def make_spec(args):
    out = args.out.expanduser().resolve()
    if args.demo:
        if args.config is not None or args.prompt_file is not None:
            raise ValueError("--demo cannot use a configuration or prompt file")
        from .runtime import make_demo_config
        config = make_demo_config(out, args.cycles or 2)
    else:
        if args.config is None:
            raise ValueError("A configuration file is required unless --demo is selected")
        config = json.loads(args.config.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("Configuration must be a JSON object")
        if args.prompt_file is not None:
            config["brief"] = args.prompt_file.read_text(encoding="utf-8")
        if args.cycles is not None:
            config["cycles"] = args.cycles
    return {"run_id": args.id, "out": str(out), "config": config,
            "simulation": args.demo,
            "activity_timeout_seconds": args.activity_timeout,
            "heartbeat_timeout_seconds": args.heartbeat_timeout}


async def worker(args, client):
    from temporalio.worker import Worker
    from .activities import SmoaActivities
    from .workflow import SmoaRun

    args.root.mkdir(parents=True, exist_ok=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            async with Worker(
                client, task_queue=args.task_queue, workflows=[SmoaRun],
                activities=[SmoaActivities(args.root).execute], activity_executor=executor,
                max_concurrent_activities=1, disable_eager_activity_execution=True,
                max_heartbeat_throttle_interval=timedelta(seconds=5),
                graceful_shutdown_timeout=timedelta(seconds=30),
            ):
                output({"state": "worker_ready", "task_queue": args.task_queue,
                        "root": str(args.root.resolve())})
                await stop.wait()
    finally:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(signum)
    return 0


async def dispatch(args):
    from temporalio.client import Client, WorkflowExecutionStatus
    from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
    from temporalio.service import RPCError
    from .workflow import SmoaRun

    client = await Client.connect(args.address, namespace=args.namespace)
    if args.command == "worker":
        return await worker(args, client)
    if args.command in ("run", "recover"):
        if args.command == "recover":
            from .runtime import read_md, recover_spec
            previous = await client.get_workflow_handle(args.from_id).describe()
            if previous.status == WorkflowExecutionStatus.RUNNING:
                raise ValueError("Previous Workflow is still running; wait for its blocked result first")
            if previous.workflow_type != "SmoaRun":
                raise ValueError("Previous Workflow is not an SMoA run")
            previous_handle = client.get_workflow_handle(previous.id, run_id=previous.run_id)
            history = previous_handle.fetch_history_events(page_size=1)
            started = await anext(history)
            payloads = started.workflow_execution_started_event_attributes.input.payloads
            inputs = await client.data_converter.decode(payloads, [dict])
            saved = read_md(args.run_dir.resolve() / "RUN.md")["spec"]
            if inputs != [saved]:
                raise ValueError("Previous Workflow input differs from this run's saved identity")
            spec = recover_spec(args.run_dir, root=args.root)
            workflow_id = f"{spec['run_id']}-recovery-{uuid.uuid4().hex}"
        else:
            spec, workflow_id = make_spec(args), args.id
        from .catalog import validate_payload
        validate_payload(spec["config"])
        handle = await client.start_workflow(
            SmoaRun.run, spec, id=workflow_id, task_queue=args.task_queue,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            id_conflict_policy=WorkflowIDConflictPolicy.FAIL,
        )
        output({"state": "started", "id": handle.id, "run_id": handle.result_run_id})
        if not args.wait:
            return 0
    else:
        handle = client.get_workflow_handle(args.id)
    if args.command == "cancel":
        await handle.cancel()
        output({"state": "cancellation_requested", "id": args.id})
        return 0
    if args.command == "status":
        description = await handle.describe()
        if description.status == WorkflowExecutionStatus.RUNNING:
            try:
                output(await handle.query(SmoaRun.status, rpc_timeout=timedelta(seconds=10)))
            except RPCError as exc:
                output({"state": "running", "id": args.id, "progress": "unavailable",
                        "detail": str(exc)})
            return 0
        if description.status != WorkflowExecutionStatus.COMPLETED:
            output({"state": description.status.name.lower(), "id": args.id})
            return 1
    result = await handle.result()
    output(result)
    return 0 if result.get("state") == "completed" else 1


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "inventory":
            import ai_inventory
            ai_inventory.main(args)
            return 0
        return asyncio.run(dispatch(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"SMoA: {exc}", file=sys.stderr)
        return 1
