"""Durable local effects, without a second workflow scheduler.

CURRENT.md is an atomic receipt ledger. Temporal schedules operations; this
module checks their prerequisites and refuses uncertain side effects. It is not
a sandbox: the configured agent and check commands run as the worker's user.
"""
from __future__ import annotations

import contextlib
import copy
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import tempfile
import threading
import time

import method
import metal
import supervision
from . import engine


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def atomic_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_md(path, value):
    atomic_text(path, "# SMoA Temporal receipt · v1\n\n```json\n" + canonical(value) + "\n```\n")


def read_md(path):
    raw = path.read_text(encoding="utf-8")
    match = re.fullmatch(r"# SMoA Temporal receipt · v1\n\n```json\n(.*)\n```\n", raw, re.S)
    if not match:
        raise RuntimeError(f"Invalid durable receipt: {path.name}")
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise RuntimeError("Duplicate key in durable receipt")
            value[key] = item
        return value
    def reject_constant(value):
        raise RuntimeError("Non-finite number in durable receipt")
    value = json.loads(match[1], object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise RuntimeError("Invalid receipt payload")
    return value


def output_path(spec, root):
    if not isinstance(spec, dict) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", spec.get("run_id", "")):
        raise ValueError("run_id must be a simple, unique identifier")
    supplied = Path(spec["out"])
    if not supplied.is_absolute():
        raise ValueError("out must be absolute")
    out = supplied.resolve()
    if root is not None and (out == root.resolve() or not out.is_relative_to(root.resolve())):
        raise ValueError("Run output must be below the worker's root")
    source = spec.get("config", {}).get("repository")
    if not spec.get("simulation") and source and out.is_relative_to(Path(source).expanduser().resolve()):
        raise ValueError("Choose a run directory outside the source repository")
    return out


@contextlib.contextmanager
def leases(out):
    out.mkdir(parents=True, exist_ok=True)
    lock_dir = Path(os.environ.get("SMOA_LOCK_DIR", str(Path.home() / ".cache/smoa")))
    lock_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        files = [stack.enter_context((lock_dir / "coordinator.lock").open("a+b")),
                 stack.enter_context((out / ".run.lock").open("a+b"))]
        for stream in files:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Host or run lease is held; do not start a second owner") from None
        yield tuple(stream.fileno() for stream in files)


class Owner:
    def __init__(self, out, operation, fds, heartbeat):
        self.out, self.fds, self.heartbeat = out, fds, heartbeat
        self.pending = {"operation": operation, "launching": False, "groups": []}
        self.processes = []
        self.failure = None
        self.done = threading.Event()
        self.thread = None

    def event(self, event, **values):
        self.pulse()
        if event == "launching":
            self.pending["launching"] = True
        elif event == "launched":
            self.pending["launching"] = False
            self.pending["groups"].append(values["pid"])
        write_md(self.out / "PENDING.md", self.pending)

    def pulse(self):
        if self.failure is not None:
            raise RuntimeError("Activity interrupted; preserve artifacts and reconcile before recovery") from self.failure

    def emit(self, event, **values):
        self.pulse()

    def beat(self):
        while not self.done.is_set():
            try:
                self.heartbeat({"operation": self.pending["operation"]})
            except BaseException as exc:
                self.failure = exc
                return
            self.done.wait(2)

    def __enter__(self):
        self.event("begin")
        self.token = engine._PROCESS.set(self)
        if self.heartbeat:
            self.thread = threading.Thread(target=self.beat, daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        if self.thread:
            self.thread.join(timeout=3)
        try:
            for proc in reversed(self.processes):
                engine.stop(proc, 2)
        finally:
            engine._PROCESS.reset(self.token)


def candidate(repo, base):
    diff, names, contents = engine.snapshot(repo, base)
    serial = {name: [mode, value.hex() if isinstance(value, bytes) else value]
              for name, (mode, value) in contents.items()}
    index = engine.git(repo, "ls-files", "--stage", "-z")
    return digest([base, diff, index, names, serial])


def sync_candidate(repo):
    # Persist the private working tree and Git objects before acknowledging it.
    # Do not follow symlinks into the user's source tree or external directories.
    for folder, dirs, files in os.walk(repo, followlinks=False):
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink() and path.is_file():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
        sync_directory(Path(folder))


def schedule(config):
    order = ["prepare"]
    for cycle in range(1, method.cycle_count(config.get("cycles", 2)) + 1):
        order += [f"phase-{role}{cycle}" for role in "IPM"] + [f"check-M{cycle}"]
    return order + ["finish"]


def validate_config(config, simulation):
    from .catalog import bind_config, validate_payload
    validate_payload(config)
    cfg = copy.deepcopy(config)
    method.cycle_count(cfg.get("cycles", 2))
    if cfg.get("commit_paths"):
        raise ValueError("Automatic commits are removed; review the private clone and diff")
    if cfg.get("fallbacks") or cfg.get("max_retries", 0):
        raise ValueError("Model fallbacks and inner retries are removed; Temporal owns retries")
    if cfg.get("backend", "metal") != "metal":
        raise ValueError("Real inference uses Metal")
    checks = cfg.get("checks")
    if not isinstance(checks, list) or not checks or any(
        not isinstance(argv, list) or not argv or any(not isinstance(s, str) or not s or "\0" in s for s in argv)
        for argv in checks
    ):
        raise ValueError("At least one explicit check argv is mandatory")
    if not isinstance(cfg.get("brief"), str) or not cfg["brief"].strip() or "\0" in cfg["brief"]:
        raise ValueError("A nonempty brief is mandatory")
    for key in ("load_timeout", "stop_timeout", "test_timeout", "agent_timeout", "thermal_timeout"):
        value = cfg.get(key, 300)
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 86400:
            raise ValueError(f"Invalid {key}")
    if not simulation:
        metal.require_host()
        cfg = bind_config(cfg)
    for phase in method.phases(cfg.get("cycles", 2)):
        profile = cfg["profiles"][cfg["sequence"][phase]]
        if not simulation:
            metal.validate_profile(profile)
            engine.profile_key(profile)
        if profile["engine"] == "omlx":
            profile["omlx_check_residency"] = True
    return cfg


def artifact_hashes(out, paths):
    hashes = {}
    for path in paths:
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
            hashes[str(path.relative_to(out))] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def verify_ledger(out, state, spec):
    if state.get("spec") != spec or state.get("schema") != 1:
        raise RuntimeError("The run identity or frozen configuration differs")
    manifest = read_md(out / "RUN.md")
    if manifest.get("spec") != spec or manifest.get("config") != state.get("config"):
        raise RuntimeError("Durable configuration differs from the frozen run manifest")
    expected = schedule(state["config"])
    records = state["records"]
    if not records or len(records) > len(expected) or [r["key"] for r in records] != expected[:len(records)]:
        raise RuntimeError("Missing or unordered operation receipts")
    for record in records:
        result = record["result"]
        operation, _, phase = record["key"].partition("-")
        expected_state = {"prepare": "prepared", "phase": "phase_completed",
                          "check": "checks_completed", "finish": "completed"}[operation]
        if (result.get("state") != expected_state or (phase and result.get("phase") != phase)
                or (operation == "finish" and not isinstance(result.get("checks"), dict))):
            raise RuntimeError("Incomplete or invalid operation receipt")
        check = result.get("checks") if record["key"] == "finish" else result if record["key"].startswith("check-") else None
        if check is not None and (check.get("candidate") != record["candidate"]
                or check.get("total") != len(state["config"]["checks"])
                or type(check.get("failed")) is not int
                or not 0 <= check["failed"] <= check["total"]
                or (record["key"] == "finish" and check["failed"] != 0)):
            raise RuntimeError("Checks receipt does not prove its accepted candidate")
        for name, expected_hash in record["artifacts"].items():
            path = out / name
            if not path.resolve().is_relative_to(out) or not path.is_file():
                raise RuntimeError("Missing or invalid durable artifact")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                    raise RuntimeError(f"Artifact changed after acceptance: {name}")
    if candidate(out / "repo", state["base"]) != state["candidate"]:
        raise RuntimeError("Candidate changed outside an accepted operation")


def check_commands(cfg, repo, out, phase, base, prefix, owner):
    before = candidate(repo, base)
    diff, names, _ = engine.snapshot(repo, base)
    paths = [out / f"{prefix}.diff", out / f"{prefix}.untracked"]
    atomic_text(paths[0], diff)
    atomic_text(paths[1], names)
    failed, text = 0, []
    for index, argv in enumerate(cfg["checks"], 1):
        owner.pulse()
        log = out / f"{prefix}-test-{index}.log"
        try:
            code, stdout = engine.job(argv, repo, cfg.get("test_timeout", 300), log)
        except TimeoutError:
            code, stdout = 124, "Check timed out; its owned process group was stopped."
        failed += int(code != 0)
        text.append(f"Check {index}, exit {code}\n{stdout}\n{log.read_text(errors='replace')}")
        paths.append(log)
    report = out / f"{prefix}.checks"
    atomic_text(report, "\n".join(text))
    paths.append(report)
    if candidate(repo, base) != before:
        raise RuntimeError("Checks modified working files; their result is not acceptable")
    return {"state": "checks_completed", "phase": phase, "failed": failed,
            "total": len(cfg["checks"]), "candidate": before}, paths


def execute_operation(spec, operation, phase=None, heartbeat=None, root=None):
    out = output_path(spec, root)
    key = operation + ("-" + phase if phase else "")
    if key not in schedule(spec["config"]):
        raise ValueError("Unknown operation or phase")
    with leases(out) as fds:
        current, pending = out / "CURRENT.md", out / "PENDING.md"
        state = read_md(current) if current.exists() else None
        if state:
            verify_ledger(out, state, spec)
            for record in state["records"]:
                if record["key"] == key:
                    if pending.exists() and read_md(pending)["operation"] == key:
                        pending.unlink()
                        sync_directory(out)
                    return record["result"]
        if pending.exists():
            raise RuntimeError("Interrupted operation requires explicit recovery; see PENDING.md")
        if state is None and operation != "prepare":
            raise RuntimeError("Prepare receipt required before any effect")
        order = schedule(state["config"] if state else spec["config"])
        if key != order[len(state["records"]) if state else 0]:
            raise RuntimeError("Required phase or checks have not completed")
        if state is None:
            if (out / "repo").exists():
                raise RuntimeError("Existing clone without a prepare receipt needs manual reconciliation")
            cfg = validate_config(spec["config"], spec.get("simulation") is True)
            write_md(out / "RUN.md", {"spec": spec, "config": cfg})
        else:
            cfg = state["config"]
        paths = []
        with Owner(out, key, fds, heartbeat) as owner:
            if operation == "prepare":
                if spec.get("simulation"):
                    for profile in cfg["profiles"].values():
                        if profile.get("studio_model_path"):
                            atomic_text(Path(profile["studio_model_path"]), "Offline simulation\n")
                repo, base = engine.provision(cfg, out, spec.get("simulation") is True)
                state = {"schema": 1, "spec": spec, "config": cfg, "base": base, "records": []}
                result = {"state": "prepared", "out": str(out)}
                paths = [out / "RUN.md"]
            else:
                repo, base = out / "repo", state["base"]
                before = candidate(repo, base)
                if operation == "phase":
                    alias = cfg["sequence"][phase]
                    profile = cfg["profiles"][alias]
                    window = supervision.context_window(profile)
                    prompt, _ = engine.request(out, phase, cfg["brief"], window)
                    # Preserve every incomplete attempt; never overwrite its evidence.
                    attempt = out / "attempts" / f"{key}-{time.time_ns()}"
                    attempt.mkdir(parents=True)
                    with engine.service(cfg, alias, phase, attempt, owner.emit,
                                        "demo" if spec.get("simulation") else "run") as server:
                        report = engine.agent_result(cfg, repo, profile, phase, prompt,
                                                     attempt / "client.log", server, window,
                                                     owner.emit, spec.get("simulation") is True)
                    method.validate(phase, report)
                    if phase[0] != "M" and candidate(repo, base) != before:
                        raise RuntimeError("Read-only phase modified the candidate")
                    path = engine.report_path(out, phase)
                    atomic_text(path, report + "\n")
                    paths = [path]
                    result = {"state": "phase_completed", "phase": phase}
                elif operation == "check":
                    engine.assert_idle(cfg)
                    result, paths = check_commands(cfg, repo, out, phase, base, phase, owner)
                else:
                    last = state["records"][-1]["result"]
                    if (last.get("state") != "checks_completed" or last.get("failed") != 0
                            or last.get("total") != len(cfg["checks"]) or last.get("candidate") != before):
                        raise RuntimeError("Final checks are missing, stale or failed")
                    engine.assert_idle(cfg)
                    final, paths = check_commands(cfg, repo, out, last["phase"], base, "final", owner)
                    if final["failed"]:
                        raise RuntimeError("Final verification failed; completion is blocked")
                    result = {"state": "completed", "out": str(out), "checks": final,
                              "diff": str(out / "final.diff"), "repository": str(repo)}
            owner.pulse()
            for proc in owner.processes:
                if engine.group_alive(proc):
                    raise RuntimeError("Owned process group remains alive; receipt withheld")
            sync_candidate(repo)
            accepted = candidate(repo, base)
            proof = result if operation == "check" else result.get("checks") if operation == "finish" else None
            if proof is not None and proof["candidate"] != accepted:
                raise RuntimeError("Candidate changed after checks; receipt withheld")
            if operation == "phase" and phase[0] != "M" and accepted != before:
                raise RuntimeError("Read-only phase modified the candidate")
            state["candidate"] = accepted
            state["records"].append({"key": key, "result": result, "candidate": state["candidate"],
                                     "artifacts": artifact_hashes(out, paths)})
            write_md(current, state)
        pending.unlink()
        sync_directory(out)
        return result


def recover_spec(out: Path, root=None):
    """Explicit CLI acknowledgement permits a fresh attempt, never success.

    Only incomplete Maker changes may become a new starting snapshot. Broken
    read-only/check invariants and uncertain launches require manual inspection.
    """
    out = out.resolve()
    manifest = read_md(out / "RUN.md")
    spec = manifest["spec"]
    if output_path(spec, root) != out:
        raise RuntimeError("Recovery directory differs from saved run")
    with leases(out):
        state = read_md(out / "CURRENT.md")
        path = out / "PENDING.md"
        if not path.exists():
            verify_ledger(out, state, spec)
            return spec
        pending = read_md(path)
        if pending["launching"]:
            raise RuntimeError("Worker died while launching; process ownership is uncertain. Inspect manually")
        for group in pending["groups"]:
            try:
                os.killpg(group, 0)
            except ProcessLookupError:
                continue
            raise RuntimeError("A recorded process group is still present; recovery blocked")
        engine.assert_idle(state["config"])
        changed = candidate(out / "repo", state["base"])
        if changed != state["candidate"]:
            if not pending["operation"].startswith("phase-M"):
                raise RuntimeError("Only an interrupted Maker may leave changes; inspect this violation manually")
            state["candidate"] = changed
        verify_ledger(out, state, spec)
        archive = out / "recovery" / f"{time.time_ns()}.md"
        write_md(archive, {"pending": pending, "candidate": changed,
                           "acknowledgement": "Operator accepts potential repeated external side effects"})
        write_md(out / "CURRENT.md", state)
        path.unlink()
        sync_directory(out)
        return spec


def make_demo_config(out: Path, cycles=2):
    method.cycle_count(cycles)
    ports = {}
    with contextlib.ExitStack() as stack:
        for name in ("unsloth", "omlx", "dwarfstar"):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1", 0))
            ports[name] = sock.getsockname()[1]
    aliases = ("U_MG15", "D_M5N", "X_I2M", "D_M5N", "U_MG15", "D_Q4")
    profiles = {}
    for alias in aliases:
        name = {"U": "unsloth", "D": "dwarfstar", "X": "omlx"}[alias[0]]
        profiles[alias] = {"engine": name, "port": ports[name], "model": alias,
                           "start": engine.DEMO + ["server", str(ports[name]), alias, str(out / "slot"), "ok"]}
        if name == "unsloth":
            profiles[alias]["studio_model_path"] = str(out / f"{alias}.simulated")
            profiles[alias]["auth_default"] = "not-needed"
    sequence = {phase: aliases[(int(phase[1:]) > 1) * 3 + "IPM".index(phase[0])]
                for phase in method.phases(cycles)}
    return {"profiles": profiles, "sequence": sequence, "cycles": cycles,
            "checks": [engine.DEMO + ["check"]], "load_timeout": 10, "stop_timeout": 2,
            "brief": "Preserve duration=0 in both exporters. Omit null and missing fields."}
