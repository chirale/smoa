#!/usr/bin/env python3
"""SMoA 0.4. Supervisor for configurable IPM cycles, without a controlling LLM."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import quote

import ai_inventory
import demo
import calibration
import role_selection
import discovery
import diagnostics
import filegnos_inventory
import filegnos_setup
import setup_tools
import launcher_setup
import local_providers
import installer
import opencode_client
import credential_store
import credential_setup
import credential_probe
import service_runtime
import method
import metal
import runtime_profiles
import supervision
import thermal

PHASES = method.phases()
DEFAULT = dict(zip(PHASES, ("U_MG15", "D_M5N", "X_I2M", "D_M5N", "U_MG15", "D_Q4")))
ROOT = Path(__file__).resolve().parent
DEMO = [sys.executable, str(ROOT / "demo.py")]


def save(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def occupied(port):
    with socket.socket() as sock:
        sock.settimeout(0.35)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def group_alive(proc):
    proc.poll()  # reap the terminated child before checking its process group
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    return True


def stop(proc, grace):
    # Only groups we created with start_new_session. Never kill by name or port.
    for sig, duration in ((signal.SIGTERM, grace), (signal.SIGKILL, 3)):
        if not group_alive(proc):
            return
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, sig)
        until = time.monotonic() + duration
        while time.monotonic() < until:
            if not group_alive(proc):
                return
            time.sleep(.05)
    if group_alive(proc):
        raise RuntimeError("The process group is still running. Transition stopped.")


def job(argv, repo, timeout, log, stdin=None, *, monitor=None, env=None):
    """Run a client or check with its own process group and timeout."""
    with log.open("ab") as err:
        proc = sp.Popen(argv, cwd=repo, stdin=sp.PIPE if stdin is not None else sp.DEVNULL,
                        stdout=sp.PIPE, stderr=err, start_new_session=True, env=env)
        try:
            if monitor is not None:
                return monitor(proc)
            stdout, _ = proc.communicate(stdin, timeout=timeout)
            return proc.returncode, stdout.decode("utf-8", "replace")
        except sp.TimeoutExpired:
            raise TimeoutError(f"Timeout for {Path(argv[0]).name}") from None
        finally:
            try:
                stop(proc, 3)
            finally:
                # communicate() leaves pipes open when monitoring stops early.
                proc.stdout.close()
                if proc.stdin is not None:
                    with contextlib.suppress(BrokenPipeError):
                        proc.stdin.close()


def profile_error(p, message, category):
    issues = [category]
    if p.get("engine") in {"unsloth", "omlx", "dwarfstar"}:
        issues.append(p["engine"] + "_affected")
    return diagnostics.DiagnosticError(message, issues)


def profile_key(p):
    """Resolve credentials in memory; never add a secret to a saved profile."""
    reference = p.get("opencode_auth")
    if reference and (not isinstance(reference, dict) or reference.get("port") != p["port"]
                      or f'{reference.get("provider")}/{reference.get("model")}' != p.get("opencode_model")):
        raise profile_error(p, "OpenCode credential reference does not match the profile; repeat discovery",
                            "credential_unavailable")
    if p.get("auth_default") is not None:
        value = p["auth_default"]
        if value != credential_probe.DEFAULTS.get(p.get("engine")):
            raise profile_error(p, "Invalid documented authentication default", "credential_unavailable")
        if reference:
            try:
                local_providers.resolve_credential(reference, default=value)
            except ValueError as exc:
                raise profile_error(p, str(exc), "credential_unavailable") from None
        return value
    if reference:
        try:
            return local_providers.resolve_credential(reference)
        except ValueError as exc:
            raise profile_error(p, str(exc), "credential_unavailable") from None
    if p.get("key_env"):
        try:
            key = credential_store.resolve(p["key_env"])
        except ValueError as exc:
            raise profile_error(p, str(exc), "credential_unavailable") from None
        if not key:
            raise profile_error(p, "Credential unavailable: " + p["key_env"] +
                                "; run smoa credentials in a terminal", "env_missing")
        if not key.strip() or not key.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in key):
            raise profile_error(p, "Invalid API key in environment variable " + p["key_env"],
                                "credential_unavailable")
        return key
    return None


def api(p, path, timeout, data=None):
    headers = {"Accept":"application/json"}
    key = profile_key(p)
    if key:
        headers["Authorization"] = "Bearer " + key
    con = http.client.HTTPConnection("127.0.0.1", p["port"], timeout=max(.1, timeout))
    try:
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        con.request("GET" if data is None else "POST", path, body=body, headers=headers)
        response = con.getresponse()
        if response.status == 503:
            raise ConnectionError("Server initializing")
        if not 200 <= response.status < 300:
            raise RuntimeError(f"{path} returned HTTP {response.status}")
        raw = response.read(4_000_000)
        return json.loads(raw) if raw else {}
    finally:
        con.close()


def check_models(p, catalog, after):
    models = catalog["data"]
    matches = [m for m in models if m.get("id") == p["model"]]
    if not matches:
        raise RuntimeError("Model ID missing from the local catalog")
    if any(m.get("loaded") is True and m.get("id") != p["model"] for m in models):
        raise RuntimeError("The server reports another model already loaded")
    if after and matches[0].get("loaded") is False:
        raise RuntimeError("The requested model is not reported as loaded")


def activate(p, proc, seconds, *, supervise=False):
    end = time.monotonic() + seconds
    def left():
        rem = end - time.monotonic()
        if rem <= 0:
            raise TimeoutError("Startup or loading timed out")
        if proc.poll() is not None:
            if supervise:
                raise supervision.Retryable("server_exit")
            raise RuntimeError("The server process exited during startup")
        if supervise and thermal.read_state() == "critical":
            raise supervision.Retryable("thermal_critical")
        return rem

    # No warmup prompt. The supervisor uses management APIs only.
    runtime_profiles.prepare(p, api, left)
    while True:
        rem = left()
        try:
            catalog = api(p, "/v1/models", min(3, rem))
            break
        except (ConnectionError, socket.timeout, http.client.RemoteDisconnected):
            time.sleep(min(.2, rem))
    check_models(p, catalog, False)
    if p["engine"] == "omlx":
        if not runtime_profiles.verify_residency(p, api, left, after=False):
            api(p, "/v1/models/" + quote(p["model"], safe="") + "/load", left(), {})
        runtime_profiles.verify_residency(p, api, left, after=True)
    # DwarfStar receives the GGUF at startup. The catalog describes the active profile.
    check_models(p, api(p, "/v1/models", left()), True)
    left()


def git(repo, *args):
    return sp.check_output(["git", *args], cwd=repo, timeout=120).decode("utf-8","replace")


def snapshot(repo, base):
    if git(repo, "rev-parse", "HEAD").strip() != base:
        raise RuntimeError("The clone's HEAD changed. Review required.")
    diff = git(repo, "diff", "--full-index", "--no-ext-diff", "--no-textconv", base, "--")
    # A previous Maker may have left untracked files. Comparing names alone
    # would miss edits to them during a read-only phase or a check.
    paths = git(repo, "ls-files", "-z", "--others", "--exclude-standard").split("\0")[:-1]
    contents = {}
    for name in paths:
        path = repo/name
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            value = os.readlink(path)
        elif stat.S_ISREG(mode):
            with path.open("rb") as fp:
                value = hashlib.file_digest(fp, "sha256").digest()
        else:
            raise RuntimeError("Unsupported untracked file type. Review required.")
        contents[name] = (mode, value)
    listing = "".join((s if s.isprintable() else json.dumps(s))+"\n" for s in paths)
    return diff, listing, contents


def report_path(out, phase):
    role, cycle = method.split_phase(phase)
    name = {"I":"investigation.md", "P":"plan.md", "M":"maker.md"}[role]
    return out / f"cycle-{cycle}" / name


def request(out, phase, brief, window=None, reductions=0, retry=False):
    role, cycle = method.split_phase(phase)
    sections = [method.instruction(phase), "Initial request\n" + brief]
    if retry:
        sections.append("This is a fresh attempt. Inspect the current repository and git diff first. "
                        "Preserve completed work and avoid repeating actions. Read only relevant lines, "
                        "limit tool output and return the required headings concisely.")
    if cycle >= 2:
        note = out / "cycle-2" / "decision.md"
        if note.is_file():
            sections.append("User clarification after the second investigation\n" + note.read_text())
    attachments = [(name, report_path(out, name).read_text()) for name in method.needs(phase)]
    if role == "I" and cycle > 1:
        for suffix in ["diff", "untracked", "checks"]:
            name = f"M{cycle - 1}." + suffix
            attachments.append((name, (out/name).read_text()))
    return supervision.fit_prompt(sections, attachments, window, reductions)


def optional_review(out, emit):
    """Optional intervention point after the inference engines have stopped."""
    report = report_path(out, "I2")
    print(f"\n{report}\n{report.read_text()}")
    try:
        note = input("Guidance for P2 and M2, Enter to delegate, Ctrl+C to stop > ").strip()
    except EOFError:
        raise RuntimeError("Review requested without an input terminal") from None
    if note:
        save(report.parent / "decision.md", note+"\n")
    emit("human_review", note=bool(note))


def resolve_brief(cfg, prompt=None, prompt_file=None):
    if prompt_file is not None:
        text = sys.stdin.read() if prompt_file == "-" else Path(prompt_file).read_text(encoding="utf-8")
    elif prompt is not None:
        text = prompt
    elif cfg.get("brief") is not None:
        text = cfg["brief"]
    elif sys.stdin.isatty():
        text = input("Initial prompt > ")
    else:
        text = sys.stdin.read()
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        raise ValueError("The initial prompt must contain valid text")
    return text


def cycle_argument(value):
    """Strict CLI parsing: do not silently truncate floats or accept signed counts."""
    if not value.isascii() or not value.isdecimal():
        raise argparse.ArgumentTypeError("cycles must be a positive integer")
    try:
        return method.cycle_count(int(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def choose_cycles(cfg, explicit=None, *, interactive=False):
    if explicit is not None:
        return method.cycle_count(explicit)
    default = method.cycle_count(cfg.get("cycles", 2))
    if not interactive:
        return default
    while True:
        try:
            answer = input(f"IPM cycles: 1, 2, or type for another number [Enter: {default}] > ").strip().lower()
            if answer == "type":
                answer = input("Number of IPM cycles > ").strip()
            if answer in ("", "1", "2"):
                return int(answer) if answer else default
            return cycle_argument(answer)
        except EOFError:
            return default
        except argparse.ArgumentTypeError:
            print("Enter a positive integer, or type to enter a custom count.", file=sys.stderr)


def cycle_config(cfg, *, require_complete=True):
    """Resolve active phases without discarding the caller's reusable assignments."""
    cycles = method.cycle_count(cfg.get("cycles", 2))
    phases = method.phases(cycles)
    sequence = cfg.get("sequence")
    if not isinstance(sequence, dict):
        raise ValueError("sequence must map IPM phases to profiles")
    for phase in sequence:
        method.split_phase(phase)
    if any(not isinstance(alias, str) or alias not in cfg["profiles"] for alias in sequence.values()):
        raise ValueError("Each phase must map to an existing profile")
    resolved = {}
    for phase in phases:
        template = phase if int(phase[1:]) <= 2 else phase[0] + "2"
        alias = sequence.get(phase, sequence.get(template))
        if alias is None:
            if require_complete:
                raise ValueError(f"Missing model assignment for {phase}; specify {template} or {phase}")
            continue
        resolved[phase] = alias
    fallbacks = cfg.get("fallbacks", {})
    if not isinstance(fallbacks, dict) or any(
            not isinstance(alias, str) or alias not in cfg["profiles"] for alias in fallbacks.values()):
        raise ValueError("Each fallback must map an IPM phase to an existing profile")
    for phase in fallbacks:
        method.split_phase(phase)
    active_fallbacks = {}
    for phase in phases:
        template = phase if int(phase[1:]) <= 2 else phase[0] + "2"
        alias = fallbacks.get(phase, fallbacks.get(template))
        if alias is not None:
            active_fallbacks[phase] = alias
    if cycles == 1 and cfg.get("review_second"):
        raise ValueError("--review-second requires at least two cycles")
    return dict(cfg, cycles=cycles, sequence=resolved, fallbacks=active_fallbacks)


def provision(cfg, out, simulation):
    repo = out / "repo"
    if simulation:
        repo.mkdir()
        git(repo, "init", "-q")
        demo.seed(repo)
        git(repo, "add", ".")
        git(repo, "-c", "user.name=SMoA", "-c", "user.email=smoa@localhost",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")
    else:
        source = Path(cfg["repository"]).resolve(strict=True)
        if out.is_relative_to(source):
            raise ValueError("Choose a run directory outside the repository")
        git(out, "clone", "--no-local", "--quiet", "--", str(source), str(repo))
        git(repo, "remote", "remove", "origin")
    return repo, git(repo, "rev-parse", "HEAD").strip()


def check_stage(cfg, repo, out, phase, base, emit):
    before = snapshot(repo, base)
    diff, others, _ = before
    save(out/(phase+".diff"), diff)
    save(out/(phase+".untracked"), others)
    failed = 0
    results = []
    for i, argv in enumerate(cfg["checks"],1):
        err = out/f"{phase}-test-{i}.log"
        try:
            status, stdout = job(argv,repo,cfg.get("test_timeout",300),err)
        except TimeoutError:
            status, stdout = 124, "Check exceeded test_timeout and was stopped."
        results.append(f"Check {i}, exit {status}\n{stdout}\n{err.read_text(errors='replace')}")
        failed += int(status != 0)
    save(out/(phase+".checks"), "\n".join(results))
    emit("checks", failed=failed, total=len(results))
    if before != snapshot(repo, base):
        raise RuntimeError("The tests modified the working files. Review required.")
    if phase == f"M{method.cycle_count(cfg.get('cycles', 2))}" and failed:
        raise RuntimeError("Final checks failed. The configured cycle budget is exhausted.")


def commit_result(repo, paths, emit):
    """Only explicitly authorized files, in the private clone and after tests."""
    if not paths:
        return
    if not isinstance(paths, list) or not all(isinstance(s, str) and s and
            not Path(s).is_absolute() and ".." not in Path(s).parts and
            s != "." and not (repo/s).is_dir() for s in paths):
        raise ValueError("commit_paths must contain only relative paths to individual files")
    git(repo, "--literal-pathspecs", "add", "--", *paths)
    if git(repo, "diff", "--name-only") or git(repo, "ls-files", "--others", "--exclude-standard"):
        raise RuntimeError("Changes outside commit_paths. The clone remains available without a commit.")
    if git(repo, "diff", "--cached", "--name-only", "-z"):
        staged = set(git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z").strip("\0").split("\0"))
        if not staged.issubset(set(paths)):
            raise RuntimeError("Index contains changes outside commit_paths")
        git(repo, "-c", "user.name=SMoA", "-c", "user.email=smoa@localhost",
            "-c", "commit.gpgsign=false", "commit", "-qm", "SMoA · verified result of configured cycles")
        emit("commit", commit=git(repo, "rev-parse", "HEAD").strip())


def validate_run(cfg, mode, *, all_profiles=False):
    if all_profiles:
        cfg = dict(cfg, cycles=method.cycle_count(cfg.get("cycles", 2)))
        cfg.setdefault("sequence", {})
        cfg.setdefault("fallbacks", {})
        if not isinstance(cfg.get("profiles"), dict) or not cfg["profiles"]:
            raise ValueError("Configure at least one benchmark candidate profile")
        if not isinstance(cfg["sequence"], dict):
            raise ValueError("sequence must map IPM phases to profiles")
        for phase, alias in cfg["sequence"].items():
            method.split_phase(phase)
            if not isinstance(alias, str) or alias not in cfg["profiles"]:
                raise ValueError("Each phase must map to an existing profile")
    else:
        cfg = cycle_config(cfg)
    if mode != "demo" and cfg.get("backend", "metal") != "metal":
        raise ValueError("Only backend='metal' is supported for real inference")
    supervision.validate(cfg, method.phases(cfg["cycles"]))

    def valid_cmd(cmd):
        return isinstance(cmd,list) and cmd and all(isinstance(s,str) and s for s in cmd)

    if mode != "probe" and (not cfg["checks"] or not all(map(valid_cmd,cfg["checks"]))):
        raise ValueError("Specify at least one check command")
    aliases = set(cfg["profiles"]) if all_profiles else (
        set(cfg["sequence"].values()) | set(cfg.get("fallbacks", {}).values()))
    for key in aliases:
        p = cfg["profiles"][key]
        if mode != "demo":
            metal.validate_profile(p)
        if p["engine"] not in ["unsloth","omlx","dwarfstar"] or not valid_cmd(p["start"]):
            raise ValueError("Invalid profile")
        supervision.context_window(p)
        if not 1024 <= p["port"] <= 65535 or not p["model"]:
            raise ValueError("Invalid port or ID")
        if p["engine"] == "unsloth" and not p.get("studio_model_path"):
            raise ValueError("Specify studio_model_path for loading before OpenCode")
        if p["engine"] == "omlx":
            p["omlx_check_residency"] = True
        if p.get("key_env") and not p.get("opencode_auth") and not p.get("auth_default") and not os.getenv(p["key_env"]):
            # Existing mac.json / selected-config.json files can reuse OpenCode
            # without forcing the user through discovery and calibration again.
            files = local_providers.config_files(Path.home(), Path(cfg.get("repository", Path.cwd())))
            provider, sep, model = p.get("opencode_model", "").partition("/")
            if sep:
                reference = local_providers.credential_reference(
                    files, {"provider": provider, "model": model, "port": p["port"]})
                if reference:
                    p["opencode_auth"] = reference
        profile_key(p)
        if (mode == "run" or all_profiles) and "/" not in p["opencode_model"]:
            raise ValueError("Specify provider/model for OpenCode")
    # Unused profiles may still be draft entries or point to unrelated ports.
    # Benchmarking explicitly validates all configured candidate profiles.
    cfg["profiles"] = {key: cfg["profiles"][key] for key in cfg["profiles"] if key in aliases}
    return cfg


def calibration_candidates(cfg):
    """Include configured candidates; keep unused placeholder drafts out of probes."""
    cfg = cycle_config(dict(cfg, sequence=cfg.get("sequence", {})), require_complete=False)
    required = set(cfg.get("sequence", {}).values()) | set(cfg.get("fallbacks", {}).values())
    cfg["profiles"] = {key: value for key, value in cfg["profiles"].items()
                       if key in required or "CHANGE_" not in json.dumps(value)}
    return cfg


def calibration_config(cfg):
    return validate_run(calibration_candidates(cfg), "probe", all_profiles=True)


def configure_roles(cfg, state, out, *, interactive=False, reusable=None):
    if state.get("state") not in {"completed", "shared_reference"}:
        return cfg
    selected = role_selection.configure(cfg, state, out, interactive=interactive, reusable=reusable)
    if selected is not cfg:
        # Keep the original reusable configuration intact. A selected copy is
        # directly usable for subsequent runs and remains private/local.
        destination = Path(out) / "selected-config.json"
        calibration._write(destination, selected)
        proposal = calibration._read(Path(out) / "role-proposal.json")
        if proposal.get("evidence_usable") is True:
            remembered = dict(state, protocol=calibration.PROTOCOL,
                              fingerprint=calibration.identity(calibration_candidates(selected)))
            calibration._write(calibration.state_path(destination), remembered)
        print(f"Confirmed configuration: {destination}", flush=True)
    return selected


def assert_idle(cfg):
    if any(occupied(port) for port in {p["port"] for p in cfg["profiles"].values()}):
        raise diagnostics.DiagnosticRuntimeError(
            "A configured port is still active. Another server will not be started.", ["port_in_use"])


@contextlib.contextmanager
def service(cfg, alias, prefix, out, emit, mode):
    """No retry can begin until both the process group and ports are clear."""
    p = cfg["profiles"][alias]
    if mode != "demo":
        thermal.wait_until_cool(cfg.get("thermal_timeout", 300), emit)
    assert_idle(cfg)
    environment = None
    if p.get("key_env"):
        environment = dict(os.environ)
        if p.get("auth_default"):
            # Public client placeholders must never enable/change server auth.
            environment.pop(p["key_env"], None)
        else:
            environment[p["key_env"]] = profile_key(p)
    with (out / (prefix+".server.log")).open("wb") as stream:
        proc = sp.Popen(p["start"], stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT,
                        cwd=p.get("cwd",str(out)), start_new_session=True, env=environment)
        try:
            emit("start", alias=alias, engine=p["engine"], pid=proc.pid)
            try:
                activate(p,proc,cfg.get("load_timeout",600),supervise=mode=="run")
            except (TimeoutError, ConnectionError, http.client.RemoteDisconnected) as exc:
                if mode != "run":
                    raise
                raise supervision.Retryable("startup_failed") from exc
            if mode != "demo":
                backend = metal.verify(p, out / (prefix+".server.log"),
                                       strict=mode != "benchmark", api=api)
                emit("backend", **backend)
            emit("ready", alias=alias)
            yield proc
        finally:
            stop(proc,cfg.get("stop_timeout",20))
            assert_idle(cfg)
            emit("stopped", alias=alias)


def agent_result(cfg, repo, profile, phase, prompt, log, server, window, emit, simulation):
    if simulation:
        code, text = job(DEMO+["agent",phase],repo,cfg.get("agent_timeout",1800),log,prompt.encode())
    else:
        argv = opencode_client.command(profile,phase,prompt)
        environment = dict(os.environ)
        provider_environment = {}
        if profile.get("opencode_auth"):
            provider_environment = local_providers.credential_environment(
                profile["opencode_auth"], default=profile.get("auth_default"))
            environment.update(provider_environment)
        if profile.get("key_env") and profile["key_env"] not in provider_environment:
            environment[profile["key_env"]] = profile_key(profile)
        code, text = job(argv,repo,cfg.get("agent_timeout",1800),log,
                         env=environment,
                         monitor=lambda client: supervision.watch(client,server,cfg,window,emit))
    if server.poll() is not None:
        raise supervision.Retryable("server_exit")
    if code:
        with log.open("rb") as err:
            err.seek(max(0, log.stat().st_size - 16384))
            reason = opencode_client.classify_error(err.read().decode("utf-8","replace"))
        if reason:
            raise supervision.Retryable(reason)
        raise RuntimeError(f"OpenCode exited with status {code}. See {log.name}.")
    try:
        return text.strip() if simulation else opencode_client.parse(text)
    except opencode_client.EmptyReportError as exc:
        raise supervision.Retryable("incomplete_report") from exc


def run_phase(cfg, out, mode, repo, base, phase, emit):
    primary = cfg["sequence"][phase]
    if mode == "probe":
        with service(cfg,primary,phase,out,emit,mode):
            return
    fallback = cfg.get("fallbacks", {}).get(phase,primary)
    retries = cfg.get("max_retries", 2) if mode == "run" else 0
    before = snapshot(repo,base)
    reductions = 0
    attempt = 0
    while True:
        alias = fallback if attempt and attempt == retries else primary
        prefix = phase if not attempt else f"{phase}.attempt-{attempt+1}"
        p = cfg["profiles"][alias]
        window = supervision.context_window(p)
        emit("attempt", attempt=attempt+1, alias=alias)
        try:
            prompt, trimmed = request(out, phase, cfg["brief"], window, reductions, attempt > 0)
            emit("assignment", quadrants=method.QUADRANTS[phase[0]], prompt_chars=len(prompt),
                 prompt_bytes=len(prompt.encode()), context_tokens=window, shortened=trimmed)
            with service(cfg,alias,prefix,out,emit,mode) as server:
                result = agent_result(cfg,repo,p,phase,prompt,out/(prefix+".client.log"),
                                      server,window,emit,mode=="demo")
            try:
                method.validate(phase,result)
            except ValueError as exc:
                save(out/(prefix+".incomplete.md"),result+"\n")
                raise supervision.Retryable("incomplete_report") from exc
        except (supervision.Retryable, opencode_client.RecoverableError) as exc:
            reason = exc.reason
            current = snapshot(repo,base)
            if current != before:
                if not phase.startswith("M"):
                    raise RuntimeError("Unexpected repository change during a read-only phase") from exc
                save(out/(prefix+".diff"),current[0])
                save(out/(prefix+".untracked"),current[1])
            if attempt >= retries:
                raise
            if reason == "prompt_too_large":
                # Never discard the operator's request to fit the same model.
                if fallback == alias:
                    raise
                attempt = retries
            else:
                attempt += 1
            if reason in ("context_limit","output_limit"):
                reductions += 1
            emit("retry", reason=reason, next_alias=fallback if attempt==retries else primary)
            continue
        # check_stage takes the corresponding post-Maker snapshot before tests.
        if not phase.startswith("M") and snapshot(repo,base)!=before:
            raise RuntimeError("Unexpected repository change during a read-only phase")
        report = report_path(out,phase)
        report.parent.mkdir(exist_ok=True)
        save(report,result+"\n")
        emit("artifact", name=str(report.relative_to(out)))
        return


def run(cfg, out, mode):
    phase = None
    t0 = time.monotonic()
    status = dict(mode=mode, state="running", cycles=cfg.get("cycles", 2), completed=[], retries=0, checks={})

    def emit(event, **kw):
        row = dict(seconds=round(time.monotonic()-t0,3),phase=phase,event=event,**kw)
        with (out/"events.jsonl").open("a") as fp:
            fp.write(json.dumps(row)+"\n")
        status.update(phase=phase, seconds=row["seconds"], last_event=event,
                      updated_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()))
        if event == "attempt":
            status.update(state="running",alias=kw["alias"],attempt=kw["attempt"])
            status.pop("metrics",None)
        elif event == "start":
            status.update(state="running",alias=kw["alias"])
        elif event in ("heartbeat","agent_metrics"):
            status["metrics"] = kw
        elif event == "thermal_wait":
            status.update(state="cooling", thermal=kw["state"])
        elif event in ("thermal","thermal_resume","thermal_timeout"):
            status["thermal"] = kw["state"]
        elif event == "retry":
            status.update(state="retrying", retries=status["retries"]+1, last_retry=kw)
        elif event == "checks":
            status["checks"][phase] = kw
        elif event == "completed":
            status["completed"].append(phase)
        elif event == "commit":
            status["commit"] = kw["commit"]
        elif event == "finished":
            status.update(state="completed")
        elif event == "blocked":
            status.update(state="blocked", reason=kw["reason"])
            if "detail" in kw:
                status["detail"] = kw["detail"]
        save(out/"status.json",json.dumps(status,indent=2)+"\n")
        print(f"{row['seconds']:7.2f}s  {phase or '--'}  {event}  {kw}", flush=True)

    try:
        cfg = validate_run(cfg,mode)
        assert_idle(cfg)
        repo = base = None
        if mode != "probe":
            if not isinstance(cfg.get("brief"),str) or not cfg["brief"].strip():
                raise ValueError("Initial prompt missing")
            repo, base = provision(cfg, out, mode=="demo")
            save(out/"request.md", cfg["brief"])
            emit("baseline", commit=base)
        for phase in method.phases(cfg["cycles"]):
            run_phase(cfg,out,mode,repo,base,phase,emit)
            if mode != "probe" and phase == "I2" and cfg.get("review_second") is True:
                optional_review(out, emit)
            if mode != "probe" and phase.startswith("M"):
                check_stage(cfg,repo,out,phase,base,emit)
            emit("completed")
        if mode != "probe":
            commit_result(repo, cfg.get("commit_paths"), emit)
        emit("finished", mode=mode)
    except BaseException as exc:
        details = {}
        if isinstance(exc, (RuntimeError, ValueError, thermal.ThermalTimeout)):
            details["detail"] = str(exc)[:300]
        emit("blocked", reason=getattr(exc,"reason",type(exc).__name__), **details)
        raise


def demo_config(out, fault="ok"):
    ports = {}
    with contextlib.ExitStack() as stack:
        for engine in ("unsloth","omlx","dwarfstar"):
            sock = stack.enter_context(socket.socket())
            sock.bind(("127.0.0.1",0))
            ports[engine] = sock.getsockname()[1]
    profiles = {}
    for key in set(DEFAULT.values()):
        engine = {"U":"unsloth","X":"omlx","D":"dwarfstar"}[key[0]]
        port = ports[engine]
        profiles[key] = dict(engine=engine,port=port,model=key,
            start=DEMO+["server",str(port),key,str(out/"slot"), fault if key=="D_M5N" else "ok"])
        if engine=="unsloth":
            marker = out/(key+".simulated")
            save(marker, "Offline simulation")
            os.environ.setdefault("SMOA_DEMO_KEY","local-simulation")
            profiles[key].update(studio_model_path=str(marker.resolve()),key_env="SMOA_DEMO_KEY")
    return dict(profiles=profiles,sequence=DEFAULT.copy(),checks=[DEMO+["check"]],
                brief="Preserve duration=0 in both exporters. Omit null and missing fields.",
                commit_paths=["mapper.py"], load_timeout=1.5 if fault=="never" else 10,stop_timeout=2)


def main():
    try:
        return _main()
    except filegnos_inventory.FilegnosError as exc:
        filegnos_setup.show_prompt(exc)
        raise SystemExit(1) from None
    except filegnos_inventory.IndexCoverageError as exc:
        print(f"SMoA stopped. {exc}", file=sys.stderr)
        raise SystemExit(1) from None


def _main():
    if sys.platform not in {"linux", "darwin"}:
        raise SystemExit("SMoA supports Linux and macOS only.")
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode",required=True)
    modes.add_parser("filegnos-check", help="Check the required local Filegnos service before setup")
    modes.add_parser("filegnos-prepare", help="Install Filegnos if missing and ensure the private service is running")
    ai_inventory.add_command(modes)
    installer.add_command(modes)
    discovery.add_command(modes)
    diagnostics.add_command(modes)
    setup_tools.add_commands(modes)
    launcher_setup.add_commands(modes)
    credential_setup.add_command(modes)
    credential_probe.add_command(modes)
    service_runtime.add_command(modes)
    diagnose = modes.add_parser("diagnose", help="Print a shareable code for existing configuration gaps")
    diagnose.add_argument("config", nargs="?", type=Path, default=installer.config_path())
    diagnose.add_argument("--strict", action="store_true", help="Exit with status 1 when configuration gaps remain")
    roles = modes.add_parser("roles", help="Review benchmark evidence and confirm or change model roles")
    roles.add_argument("config", type=Path, help="Configuration containing candidate profiles")
    roles.add_argument("--report", type=Path, required=True, help="Local calibration.json to review")
    roles.add_argument("--out", type=Path, help="New directory for recommendations and selected configuration")
    roles.add_argument("--cycles", type=cycle_argument, help="Number of IPM cycles (default: 2)")
    for mode in ("demo","probe","run","benchmark"):
        p=modes.add_parser(mode)
        p.add_argument("--out",type=Path,help="New directory outside the project")
        p.add_argument("--cycles",type=cycle_argument,help="Number of IPM cycles (default: 2)")
        if mode=="demo":
            p.add_argument("--fault", choices=("ok","wrong","never"), default="ok")
        else:
            p.add_argument("config",nargs="?",type=Path,default=installer.config_path(),
                           help="Local JSON file, default: ~/.config/smoa/mac.json")
        if mode=="run":
            group=p.add_mutually_exclusive_group()
            group.add_argument("--prompt",help="Initial request")
            group.add_argument("--prompt-file",help="UTF-8 file or - for standard input")
            p.add_argument("--review-second",action="store_true",help="Allow a note between I2 and P2")
            p.add_argument("--skip-calibration",action="store_true",
                           help="Skip and remember the initial calibration offer")
        if mode=="benchmark":
            p.add_argument("--yes",action="store_true",help="Authorize calibration without a prompt")
    args = parser.parse_args()
    if args.mode == "install":
        if (args.from_setup is not None) != args.confirm_reinstall:
            parser.error("--from-setup CONFIG and --confirm-reinstall must be used together")
        if args.from_setup is not None and (args.assistant_setup or args.history or args.with_history):
            parser.error("--from-setup cannot start another setup or read history")
    os.umask(0o077)
    if args.mode == "filegnos-prepare":
        print(json.dumps(filegnos_setup.prepare(interactive=True)))
        return 0
    if args.mode == "prepare-setup":
        return launcher_setup.prepare(args)
    assistant = getattr(args, "assistant_setup", False)
    needs_index = args.mode in {"filegnos-check", "inventory", "install", "discover", "serve", "probe",
                                "run", "benchmark", "validate-setup", "publish-setup", "launcher-check"}
    if not assistant and (needs_index or getattr(args, "show_inventory", False)):
        # A shell started after setup may still use the original system Python.
        # Switch before performing any discovery, prompts or writes.
        python = filegnos_setup.existing_interpreter()
        if python is not None:
            code = sp.run([str(python), "-B", str(ROOT / "smoa.py"), *sys.argv[1:]]).returncode
            if code:
                raise SystemExit(code)
            return 0
    if args.mode == "inventory":
        return ai_inventory.main(args)
    if not assistant and args.mode in {"filegnos-check", "install", "discover", "serve", "probe", "run", "benchmark"}:
        # Fail before reading history, offering a scaffold or copying a different prompt.
        filegnos_inventory.Filegnos().check()
        if args.mode == "filegnos-check":
            return 0
    if args.mode == "serve":
        code = service_runtime.main(args, runtime=sys.modules[__name__])
        if code:
            raise SystemExit(code)
        return 0
    if args.mode == "credentials":
        return credential_setup.main(args)
    if args.mode == "credential-probe":
        code = credential_probe.main(args)
        if code:
            raise SystemExit(code)
        return 0
    if args.mode=="install":
        try:
            return installer.main(args)
        except installer.InstallConflict as exc:
            copies = installer.other_installations()
            if not copies:
                raise
            print(f"SMoA stopped. {exc}", file=sys.stderr)
            print(diagnostics.format_code(["runtime_failure"]), file=sys.stderr)
            # Explicit --assistant-setup already presented its prompt before installation.
            if not assistant:
                launcher_setup.handoff(installer.config_path(), args.repo or Path.cwd(),
                                       ROOT / "smoa.py", copies=copies)
            raise SystemExit(1) from None
    if args.mode=="discover":
        return discovery.main(args)
    if args.mode=="decode":
        return diagnostics.main(args)
    if args.mode in ("setup-prompt", "launcher-check", "machine-info"):
        code = launcher_setup.main(args)
        if code:
            raise SystemExit(code)
        return 0
    if args.mode in ("validate-setup", "publish-setup", "backup-setup"):
        code = setup_tools.main(args)
        if code:
            raise SystemExit(code)
        return 0
    if args.mode=="diagnose":
        code = discovery.diagnose(args.config)
        if args.strict and code:
            raise SystemExit(1)
        return code
    if args.mode in ("run","probe","benchmark"):
        try:
            metal.require_host()
        except RuntimeError as exc:
            raise diagnostics.DiagnosticRuntimeError(str(exc), ["unsupported_host"]) from None
    if args.mode in ("run","probe","benchmark","roles") and not args.config.is_file():
        raise diagnostics.DiagnosticError("Configuration missing. Run install or specify the path to mac.json",
                                          ["config_missing"])
    try:
        cfg = None if args.mode == "demo" else json.loads(args.config.read_text())
    except (ValueError, OSError):
        raise diagnostics.DiagnosticError("Cannot read valid configuration JSON", ["config_invalid"]) from None
    if args.mode != "demo" and not isinstance(cfg, dict):
        raise diagnostics.DiagnosticError("Configuration must be a JSON object", ["config_invalid"])
    if args.out:
        out=args.out.resolve()
        if args.mode == "run" and out.is_relative_to(Path(cfg["repository"]).resolve()):
            raise ValueError("Choose a run directory outside the repository")
        out.mkdir(parents=True,exist_ok=False)
    else:
        out=Path(tempfile.mkdtemp(prefix="smoa-")).resolve()
        if args.mode == "run" and out.is_relative_to(Path(cfg["repository"]).resolve()):
            out.rmdir()  # This is the empty directory just created by mkdtemp.
            raise ValueError("Choose a run directory outside the repository")
    print("Working directory",out,flush=True)
    if args.mode=="demo":
        cfg=demo_config(out,args.fault)
    cfg["cycles"] = choose_cycles(cfg, args.cycles, interactive=(
        args.mode == "run" and args.prompt_file != "-" and sys.stdin.isatty()))
    if args.mode == "roles":
        configure_roles(calibration_candidates(cfg), {"state": "completed", "report": str(args.report.resolve())},
                        out, interactive=sys.stdin.isatty(), reusable=cfg)
        return
    if args.mode != "demo":
        selected = calibration_candidates(cfg) if args.mode == "benchmark" else cycle_config(cfg)
        aliases = set(selected["profiles"]) if args.mode == "benchmark" else (
            set(selected["sequence"].values()) | set(selected["fallbacks"].values()))
        draft = {"profiles": {key: cfg["profiles"][key] for key in sorted(aliases)}}
        if args.mode == "run":
            draft["repository"] = cfg["repository"]
        missing = discovery.placeholder_fields(draft)
        if missing:
            raise diagnostics.DiagnosticError(
                "Selected configuration incomplete: " + ", ".join(missing) +
                f". Configuration: {args.config}. "
                "Generate a new setup prompt with install_prompt.zsh, or use "
                "discover --with-history --out NEW-CONFIG.json. "
                "An existing draft is not refreshed automatically.",
                discovery.configuration_issues(dict(cfg, profiles=draft["profiles"]),
                                               include_project=args.mode == "run") | {"placeholders"})
        if args.mode=="run":
            if args.review_second and (args.prompt_file=="-" or not sys.stdin.isatty()):
                raise ValueError("For --review-second, use a terminal and provide the prompt as text or a file")
            cfg["brief"]=resolve_brief(cfg,args.prompt,args.prompt_file)
            cfg["review_second"]=args.review_second
    # POSIX-only supervision stays out of portable setup and inventory.
    import fcntl
    # One lock shared by supervisor runs for the same user.
    lock_dir=Path.home()/".cache"/"smoa" if args.mode!="demo" else out
    lock_dir.mkdir(parents=True,exist_ok=True)
    with (lock_dir/"coordinator.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another SMoA run is already active") from None
        if args.mode in ("run", "benchmark"):
            # Validate before offering costly work. Calibration uses its own
            # synthetic checks and does not require a project for benchmarking.
            if args.mode == "run":
                validate_run(cfg, "run")
            checked = calibration_config(cfg) if args.mode == "benchmark" else calibration_candidates(cfg)
            state = calibration.offer(
                checked, args.config, out, sys.modules[__name__],
                decision=("yes" if args.mode == "benchmark" and args.yes else
                          "skip" if args.mode == "run" and args.skip_calibration else None),
                interactive=sys.stdin.isatty() and not (args.mode == "run" and args.prompt_file == "-"),
                force=args.mode == "benchmark")
            configured = configure_roles(checked, state, out, interactive=(
                sys.stdin.isatty() and not (args.mode == "run" and args.prompt_file == "-")), reusable=cfg)
            if configured is not checked:
                cfg = configured
            if args.mode == "benchmark":
                print("Calibration:", state["state"], flush=True)
                if state["state"] == "completed":
                    print(f"Passed {state['passed']}/{state['total']} profiles. Report: {state['report']}", flush=True)
                    if state["passed"] != state["total"]:
                        raise diagnostics.DiagnosticRuntimeError(
                            "Calibration completed with unsuccessful profiles; inspect the report", ["calibration_failed"])
                return
        run(cfg,out,args.mode)


if __name__=="__main__":
    def interrupted(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Run interrupted")
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,sp.SubprocessError,http.client.HTTPException) as exc:
        detail = str(exc)
        if not isinstance(exc, (diagnostics.DiagnosticError, diagnostics.DiagnosticRuntimeError)):
            detail += "\n" + diagnostics.format_report(["runtime_failure"])
        sys.exit(f"SMoA stopped. {detail}")
