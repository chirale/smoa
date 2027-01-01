"""Local execution primitives; Temporal owns ordering and retry policy.

These bounded process and model guards are retained from SMoA. All children
inherit the host/run leases so a killed worker cannot free a live child's slot.
"""
from __future__ import annotations
import contextlib
import contextvars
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
import time
from urllib.parse import quote
import demo
import diagnostics
import credential_store
import credential_probe
import local_providers
import method
import metal
import opencode_client
import runtime_profiles
import supervision
import thermal

ROOT = Path(__file__).resolve().parent.parent
DEMO = [sys.executable, str(ROOT / "demo.py")]
_PROCESS = contextvars.ContextVar("smoa_processes", default=None)

def launch(*args, **kwargs):
    owner = _PROCESS.get()
    if owner:
        owner.event("launching")
        kwargs["pass_fds"] = owner.fds
    proc = sp.Popen(*args, **kwargs)
    if owner:
        owner.processes.append(proc)
        owner.event("launched", pid=proc.pid)
    return proc

def save(path, text):
    from .runtime import atomic_text
    atomic_text(path, text)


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
        proc = launch(argv, cwd=repo, stdin=sp.PIPE if stdin is not None else sp.DEVNULL,
                        stdout=sp.PIPE, stderr=err, start_new_session=True, env=env)
        try:
            if monitor is not None:
                return monitor(proc)
            deadline = time.monotonic() + timeout
            while True:
                owner = _PROCESS.get()
                if owner:
                    owner.pulse()
                left = deadline - time.monotonic()
                if left <= 0:
                    raise sp.TimeoutExpired(argv, timeout)
                try:
                    stdout, _ = proc.communicate(stdin, timeout=min(.5, left))
                    break
                except sp.TimeoutExpired:
                    stdin = None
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
        raise profile_error(p, "OpenCode credential reference does not match the configured profile",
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
                                "; configure its environment or Keychain reference", "env_missing")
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
        owner = _PROCESS.get()
        if owner:
            owner.pulse()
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
        proc = launch(p["start"], stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT,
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
