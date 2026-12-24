"""Opt-in, bounded local calibration. No imports of or dependency cycle with smoa."""
from __future__ import annotations

import copy
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import metal
import calibration_exchange
import model_inventory
import supervision

PROTOCOL = 2
GENERATION_PROMPT = 'Return exactly this JSON object, without Markdown: {"answer":42}'
CODE_PROMPT = (
    "Read filter_values.py in this repository. Fix keep_values so that it removes only None "
    "and preserves zero, False, empty strings, and other values in their original order. "
    "Edit only filter_values.py using your file tools. Do not commit or delegate. "
    "Report what you changed briefly."
)
SEED = "def keep_values(values):\n    return [value for value in values if value]\n"
ROLE_PROMPTS = {
    "investigation": (
        "Investigate this Python function against its requirement: values greater than or equal to 10 "
        "must return 'large'; other values return 'small'.\n"
        "1: def bucket(value):\n2:     return 'large' if value > 10 else 'small'\n"
        "Return only a JSON object with fault_line (integer), input (one number), actual (string), "
        "and expected (string). Identify a failing boundary case. No explanation or code changes."
    ),
    "plan": (
        "Plan a minimal fix in lookup.py. Current code: def lookup(items, key, default): "
        "return items.get(key) or default. Requirement: use default only when key is absent; "
        "preserve every stored value including None. Return only JSON with edits (a list of objects "
        "with file and strategy) and tests (a list of scenario names). Choose one strategy from "
        "membership_check, truthiness_check, type_coercion, catch_all_exception. Choose relevant tests "
        "from missing_key, zero, false, empty_string, stored_none, ordinary_value, network_retry, "
        "database_migration. No implementation or explanation."
    ),
    "review": (
        "Review this proposed fix independently. Requirement: remove only None, preserving all other "
        "JSON values in order. Proposed code: def keep(values): return [v for v in values if v or v == 0]. "
        "The existing test [None, 0, 1] passed. Find a counterexample if the fix is incomplete. "
        "Return only JSON with verdict ('accept' or 'reject'), input (a list of at most 16 values), "
        "actual (list), expected (list). No explanation."
    ),
}


def profiles(cfg):
    """Every configured candidate is eligible, including models absent from the catalog."""
    return list(cfg["profiles"].items())


def roots(profile):
    found = []
    for key in ("studio_model_path", "model_path"):
        if profile.get(key):
            found.append(Path(profile[key]).expanduser())
    argv = profile.get("start", [])
    for i, value in enumerate(argv[:-1]):
        if value in {"-m", "--model", "--model-dir"}:
            path = Path(argv[i + 1]).expanduser()
            if not path.is_absolute():
                path = Path(profile.get("cwd", Path.cwd())) / path
            if value == "--model-dir" and (path / profile["model"]).is_dir():
                path /= profile["model"]
            found.append(path)
    return list(dict.fromkeys(found))


def machine():
    result = {"system": platform.system(), "release": platform.release(),
              "machine": platform.machine(), "node": platform.node(),
              "processor": platform.processor() or None, "hardware_model": None,
              "memory_bytes": None, "cpu_cores": None, "gpu_cores": None}

    def positive_integer(value):
        if type(value) is int:
            return value if value > 0 else None
        if isinstance(value, str):
            value = value.strip()
            if value.isascii() and value.isdecimal():
                number = int(value)
                return number if number > 0 else None
        return None

    if result["system"] == "Darwin":
        try:
            raw = subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "hw.model", "hw.memsize", "machdep.cpu.brand_string", "hw.physicalcpu"],
                timeout=2, stderr=subprocess.DEVNULL).decode("utf-8", "replace").splitlines()
            if len(raw) == 4:
                result.update(hardware_model=raw[0] or None, memory_bytes=positive_integer(raw[1]),
                              processor=raw[2] or None, cpu_cores=positive_integer(raw[3]))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        try:
            # Apple publishes this JSON shape, including sppci_cores, at
            # https://education.apple.com/story/250015353. Keep only the
            # built-in Apple GPU's count, never display IDs or serial numbers.
            raw = subprocess.check_output(
                ["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"],
                timeout=5, stderr=subprocess.DEVNULL)
            data = json.loads(raw) if len(raw) <= 1024 * 1024 else {}
            records = data.get("SPDisplaysDataType", []) if isinstance(data, dict) else []
            if isinstance(records, list):
                candidates = [row for row in records if isinstance(row, dict)
                              and row.get("sppci_bus") == "spdisplays_builtin"
                              and row.get("sppci_device_type") == "spdisplays_gpu"
                              and row.get("spdisplays_vendor") in {None, "sppci_vendor_Apple"}
                              and isinstance(row.get("sppci_model"), str)
                              and row["sppci_model"].startswith("Apple ")]
                if len(candidates) == 1:
                    result["gpu_cores"] = positive_integer(candidates[0].get("sppci_cores"))
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            pass
    return result


def identity(cfg):
    """Use declared settings and file metadata, never read API-key values or weights."""
    items = []
    for alias, profile in profiles(cfg):
        files = []
        for root in roots(profile):
            candidates = [root]
            if root.is_dir():
                candidates += sorted(p for p in root.iterdir()
                                     if p.is_file() and p.suffix in {".json", ".gguf", ".safetensors"})
            elif root.suffix.lower() == ".gguf" and root.is_file():
                # The launch path names only shard 1; changing any sibling must
                # invalidate calibration for the complete selected variant.
                candidates = [root.parent / name for name in sorted(model_inventory._individual(root))]
            for path in candidates:
                try:
                    info = path.stat()
                    files.append([str(path.resolve()), info.st_size, info.st_mtime_ns])
                except OSError:
                    files.append([str(path), None, None])
        for executable in (profile.get("start", [""])[0], profile.get("opencode_bin", "opencode")):
            path = Path(executable)
            if not path.is_absolute() and any(separator in executable for separator in ("/", "\\")):
                path = Path(profile.get("cwd", Path.cwd())) / path
            binary = str(path) if path.is_file() else shutil.which(executable)
            if binary:
                info = Path(binary).stat()
                files.append([str(Path(binary).resolve()), info.st_size, info.st_mtime_ns])
        # Exclude transient information added by runtime adapters.
        settings = {k: v for k, v in profile.items()
                    if not k.startswith("_") and k not in {"omlx_check_residency", "opencode_auth"}}
        items.append({"alias": alias, "profile": settings, "files": files})
    payload = {"protocol": PROTOCOL, "machine": machine(), "profiles": items,
               "settings": cfg.get("calibration", {})}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".calibration-", delete=False) as fp:
        temporary = Path(fp.name)
        try:
            os.chmod(temporary, 0o600)
            json.dump(value, fp, indent=2)
            fp.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def state_path(config_path):
    return Path(config_path).with_suffix(".calibration.json")


def _read(path):
    try:
        if path.stat().st_size > 4_000_000:
            return {}
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def limits(cfg):
    settings = cfg.get("calibration", {})
    if not isinstance(settings, dict):
        raise ValueError("calibration must be an object")
    result = {}
    for name, default in (("load_timeout", 120), ("request_timeout", 30), ("agent_timeout", 120)):
        value = settings.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 1 <= value <= 600:
            raise ValueError(f"calibration.{name} must be between 1 and 600 seconds")
        result[name] = value
    return result


def offer(cfg, config_path, out, supervisor, *, decision=None, interactive=True, force=False):
    """Return cached/current state. No live probes before an affirmative decision.

    `force` bypasses saved choices for an explicit benchmark command, but never
    implies consent. Noninteractive invocation requires decision='yes'.
    A saved skip/later choice suppresses future prompts until force=True or the
    fingerprint changes; interrupted calibration also requires explicit rerun.
    """
    if decision not in {None, "yes", "skip", "later"}:
        raise ValueError("Unknown calibration decision")
    fingerprint = identity(cfg)
    target = state_path(config_path)
    previous = _read(target)
    if (decision is None and not force and previous.get("fingerprint") == fingerprint
            and previous.get("state") != "shared_reference"):
        return previous
    budget = limits(cfg)
    if decision is None and not force:
        catalog = Path(cfg.get("calibration_catalog", Path(__file__).with_name("calibrations")))
        match = calibration_exchange.find_match(cfg, machine(), catalog, protocol=PROTOCOL)
        if match is not None:
            state = {"protocol": PROTOCOL, "fingerprint": fingerprint,
                     "state": "shared_reference", "source": "shared_reference",
                     "reference": match, "locally_measured": False,
                     "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            _write(Path(out) / "calibration-reference.json", state)
            _write(target, state)
            print("Reusing matching shared calibration as a reference. "
                  "Runtime model, Metal and project checks still run. "
                  "Use benchmark to measure this machine locally.", flush=True)
            return state
    if decision is None and interactive:
        count = len(profiles(cfg))
        print(f"Initial Metal calibration: {count} configured profiles, one loaded at a time. "
              f"Per profile: load up to {budget['load_timeout']:g}s, four structured requests "
              f"up to {budget['request_timeout']:g}s each, coding task {budget['agent_timeout']:g}s, "
              "plus cooling, checks and shutdown. No downloads. Results stay local.")
        while True:
            try:
                answer = input("Run calibration? [yes / later (default) / skip] > ").strip().lower()
            except EOFError:
                answer = "later"
            if answer in {"yes", "y", "later", "", "skip"}:
                decision = "yes" if answer in {"yes", "y"} else answer or "later"
                break
            print("Enter yes, later or skip.")
    if decision is None:
        if force:
            raise ValueError("Noninteractive benchmark requires --yes; no services started")
        return {"state": "not_requested", "fingerprint": fingerprint}
    state = {"protocol": PROTOCOL, "fingerprint": fingerprint, "state": decision,
             "updated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if decision != "yes":
        _write(target, state)
        return state
    metal.require_host()
    for _, profile in profiles(cfg):
        metal.validate_profile(profile)
    validate = getattr(supervisor, "validate_run", None)
    if callable(validate):
        # Candidate-only requirements (such as API-key variables) apply only
        # after consent to launch them, not to a skipped/cached project run.
        validate(cfg, "probe", all_profiles=True)
    state.update(state="running", report=str(Path(out) / "calibration.json"))
    _write(target, state)
    try:
        report = run(cfg, out, supervisor)
    except BaseException:
        state["state"] = "interrupted"
        _write(target, state)
        raise
    state.update(state="completed", passed=sum(r["state"] == "passed" for r in report["profiles"]),
                 total=len(report["profiles"]))
    _write(target, state)
    exported = calibration_exchange.export(cfg, report, out)
    state["share_report"] = str(exported["report"])
    state["github_prompt"] = str(exported["prompt"])
    _write(target, state)
    print("Optional GitHub contribution: copy the following self-contained prompt. "
          "It contains the complete shareable report; nothing is uploaded.", flush=True)
    print(Path(exported["prompt"]).read_text(encoding="utf-8"), flush=True)
    return state


def _catalog(api, profile, timeout):
    data = api(profile, "/v1/models", timeout)
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise ValueError("Invalid live model catalog")
    # Do not persist arbitrary provider fields (URLs, credentials, full prompts).
    return [{key: row.get(key) for key in ("id", "loaded", "quantization", "context_length")}
            for row in data["data"] if isinstance(row, dict) and isinstance(row.get("id"), str)]


def _json_probe(supervisor, profile, timeout):
    start = time.monotonic()
    response = supervisor.api(profile, "/v1/chat/completions", timeout,
                              {"model": profile["model"], "messages": [{"role": "user", "content": GENERATION_PROMPT}],
                               "temperature": 0, "max_tokens": 128, "stream": False})
    seconds = time.monotonic() - start
    try:
        content = response["choices"][0]["message"]["content"]
        passed = isinstance(content, str) and json.loads(content) == {"answer": 42}
    except (KeyError, IndexError, TypeError, ValueError):
        passed = False
    usage = response.get("usage", {}) if isinstance(response, dict) else {}
    tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    if type(tokens) is not int or tokens < 0:
        tokens = None
    return {"passed": passed, "seconds": round(seconds, 3), "completion_tokens": tokens,
            "output_tokens_per_second": tokens / seconds if tokens is not None and seconds > 0 else None,
            "timing_scope": "whole non-streaming request, including prompt processing"}


def _role_probe(supervisor, profile, role, timeout):
    """One independent structured microcase; validate facts, never free-text reasoning."""
    started = time.monotonic()
    response = supervisor.api(profile, "/v1/chat/completions", timeout,
                              {"model": profile["model"], "messages": [{"role": "user", "content": ROLE_PROMPTS[role]}],
                               "temperature": 0, "max_tokens": 256, "stream": False})
    answer = None
    try:
        content = response["choices"][0]["message"]["content"]
        answer = json.loads(content) if isinstance(content, str) else None
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    checks = {"structured_response": isinstance(answer, dict)}
    if isinstance(answer, dict):
        if role == "investigation":
            checks.update(correct_location=type(answer.get("fault_line")) is int and answer["fault_line"] == 2,
                          boundary_counterexample=type(answer.get("input")) in (int, float) and answer["input"] == 10,
                          observed_results=answer.get("actual") == "small" and answer.get("expected") == "large")
        elif role == "plan":
            checks["minimal_edit"] = answer.get("edits") == [{"file": "lookup.py", "strategy": "membership_check"}]
            tests = answer.get("tests")
            checks["acceptance_cases"] = (isinstance(tests, list) and all(isinstance(v, str) for v in tests)
                                          and len(tests) == 6 and set(tests) == {
                                              "missing_key", "zero", "false", "empty_string", "stored_none", "ordinary_value"})
        elif role == "review":
            values = answer.get("input")
            valid = isinstance(values, list) and 0 < len(values) <= 16
            if valid:
                actual = [v for v in values if v or v == 0]
                expected = [v for v in values if v is not None]
                # JSON booleans and numbers are different values even though
                # Python list equality treats False and 0 as equal.
                canonical = lambda value: json.dumps(value, sort_keys=True, allow_nan=False)
                checks.update(rejects_incomplete_fix=answer.get("verdict") == "reject",
                              counterexample_reproduces=actual != expected,
                              observed_results=canonical(answer.get("actual")) == canonical(actual)
                              and canonical(answer.get("expected")) == canonical(expected))
            else:
                checks["counterexample_reproduces"] = False
    return {"passed": all(checks.values()), "seconds": round(time.monotonic() - started, 3),
            "checks": checks, "scope": f"one structured {role} microcase; no repository tools",
            "timing_scope": "whole non-streaming request, including prompt processing"}


def _code_probe(supervisor, cfg, profile, server, directory, emit):
    repo = directory / "repo"
    repo.mkdir()
    supervisor.git(repo, "init", "-q")
    (repo / "filter_values.py").write_text(SEED, encoding="utf-8")
    supervisor.git(repo, "add", "filter_values.py")
    supervisor.git(repo, "-c", "user.name=SMoA", "-c", "user.email=smoa@localhost",
                   "-c", "commit.gpgsign=false", "commit", "-qm", "Calibration fixture")
    base = supervisor.git(repo, "rev-parse", "HEAD").strip()
    start = time.monotonic()
    supervisor.agent_result(cfg, repo, profile, "M1", CODE_PROMPT, directory / "agent.log",
                            server, supervision.context_window(profile), emit, False)
    changed = (repo / "filter_values.py").read_text(encoding="utf-8") != SEED
    unchanged_head = supervisor.git(repo, "rev-parse", "HEAD").strip() == base
    changes = supervisor.git(repo, "status", "--porcelain", "--untracked-files=all").splitlines()
    only_target = all(line[3:] == "filter_values.py" for line in changes)
    before_checks = supervisor.snapshot(repo, base)
    completion = secrets.token_hex(24)
    # Assertions live in supervisor argv, outside the agent-editable fixture.
    check = ("import importlib.util; s=importlib.util.spec_from_file_location('fixture','filter_values.py'); "
             "m=importlib.util.module_from_spec(s); s.loader.exec_module(m); "
             "values=[None,0,False,'',1,'x',None]; result=m.keep_values(values); "
             "assert result==[0,False,'',1,'x']; assert len(result)==5; "
             "assert type(result[0]) is int and type(result[1]) is bool; "
             "assert m.keep_values([])==[]; assert m.keep_values([None,None])==[]; "
             f"print({completion!r})")
    code, stdout = supervisor.job([sys.executable, "-I", "-B", "-c", check], repo, 10, directory / "check.log")
    checks_completed = code == 0 and stdout.strip() == completion
    checks_read_only = supervisor.snapshot(repo, base) == before_checks
    return {"passed": changed and unchanged_head and only_target and checks_completed and checks_read_only,
            "seconds": round(time.monotonic() - start, 3), "check_exit": code,
            "checks_completed": checks_completed, "checks_read_only": checks_read_only,
            "file_edit_observed": changed, "only_expected_file_changed": only_target,
            "head_unchanged": unchanged_head,
            "scope": "one OpenCode file-tool repair with external assertions"}


def run(cfg, out, supervisor):
    out = Path(out)
    result_path = out / "calibration.json"
    budget = limits(cfg)
    bounded = copy.deepcopy(cfg)
    bounded.update(load_timeout=budget["load_timeout"], agent_timeout=budget["agent_timeout"],
                   idle_timeout=min(60, budget["agent_timeout"]), thermal_timeout=30,
                   stop_timeout=min(cfg.get("stop_timeout", 20), 30), max_retries=0)
    report = {"protocol": PROTOCOL, "fingerprint": identity(cfg), "state": "running", "machine": machine(), "limits": budget,
              "profiles": [], "limitations": ["One trial per case; no general model ranking.",
                                               "No energy or actual memory-release measurement.",
                                               "Engine version unknown unless provided in configuration."]}
    _write(result_path, report)
    started = time.monotonic()
    try:
        for index, (alias, profile) in enumerate(profiles(bounded), 1):
            folder = out / f"calibration-{index}"
            folder.mkdir()
            row = {"alias": alias, "engine": profile["engine"], "model": profile["model"],
                   "engine_version": profile.get("engine_version"),
                   "engine_version_source": "configuration" if profile.get("engine_version") else "unknown",
                   "state": "running",
                   "weights": model_inventory.scan(roots(profile)), "live_models": [],
                   "json": None, "coding": None,
                   "roles": {role: None for role in ("investigation", "plan", "review", "make")}}
            report["profiles"].append(row)
            _write(result_path, report)

            def emit(event, **details):
                with (folder / "events.jsonl").open("a", encoding="utf-8") as fp:
                    fp.write(json.dumps({"event": event, **details}) + "\n")

            start = time.monotonic()
            # Startup/shutdown failures escape this context and stop calibration;
            # continuing after uncertain process cleanup would violate isolation.
            with supervisor.service(bounded, alias, "load", folder, emit, "benchmark") as server:
                row["startup_and_load_seconds"] = round(time.monotonic() - start, 3)
                row["metal"] = metal.verify(profile, folder / "load.server.log", strict=False, api=supervisor.api)
                row["live_models"] = _catalog(supervisor.api, profile, budget["request_timeout"])
                if not row["metal"]["verified"]:
                    row["state"] = "backend_unverified"
                else:
                    probes = [("json", lambda: _json_probe(supervisor, profile, budget["request_timeout"]))]
                    probes.extend((role, lambda role=role: _role_probe(supervisor, profile, role, budget["request_timeout"]))
                                  for role in ROLE_PROMPTS)
                    probes.append(("coding", lambda: _code_probe(supervisor, bounded, profile, server, folder, emit)))
                    for name, probe in probes:
                        target = row["roles"] if name in ROLE_PROMPTS else row
                        try:
                            target[name] = probe()
                            if name == "coding":
                                row["roles"]["make"] = dict(row["coding"])
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError,
                                http.client.HTTPException) as exc:
                            target[name] = {"passed": False, "error_type": type(exc).__name__}
                            if name == "coding":
                                row["roles"]["make"] = dict(row["coding"])
                            # A timed-out HTTP request may still be generating.
                            # Stop this service before any further inference.
                            break
                    complete = [row["json"], *row["roles"].values()]
                    row["state"] = "passed" if all(score and score["passed"] for score in complete) else "failed"
            row["total_seconds"] = round(time.monotonic() - start, 3)
            _write(result_path, report)
            print(f"Calibration {index}: {alias}: {row['state']}", flush=True)
        report["state"] = "completed"
    except BaseException as exc:
        report.update(state="blocked", error_type=type(exc).__name__)
        if report["profiles"]:
            report["profiles"][-1]["state"] = "blocked"
        raise
    finally:
        report["seconds"] = round(time.monotonic() - started, 3)
        _write(result_path, report)
    return report
