#!/usr/bin/env python3
"""SMoA 0.4. POSIX supervisor for two IPM cycles, without a controlling LLM."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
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

import demo
import discovery
import installer
import opencode_client
import method
import runtime_profiles
import supervision
import thermal

PHASES = ("I1", "P1", "M1", "I2", "P2", "M2")
DEFAULT = dict(zip(PHASES, ("U_MG15", "D_M5N", "X_I2M", "X_G4", "U_MG15", "U_QCN")))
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


def job(argv, repo, timeout, log, stdin=None, *, monitor=None):
    """Run a client or check with its own process group and timeout."""
    with log.open("ab") as err:
        proc = sp.Popen(argv, cwd=repo, stdin=sp.PIPE if stdin is not None else sp.DEVNULL,
                        stdout=sp.PIPE, stderr=err, start_new_session=True)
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


def api(p, path, timeout, data=None):
    headers = {"Accept":"application/json"}
    if p.get("key_env"):
        headers["Authorization"] = "Bearer " + os.environ[p["key_env"]]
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
    name = {"I":"investigation.md", "P":"plan.md", "M":"maker.md"}[phase[0]]
    return out / ("cycle-" + phase[1]) / name


def request(out, phase, brief, window=None, reductions=0, retry=False):
    sections = [method.instruction(phase), "Initial request\n" + brief]
    if retry:
        sections.append("This is a fresh attempt. Inspect the current repository and git diff first. "
                        "Preserve completed work and avoid repeating actions. Read only relevant lines, "
                        "limit tool output and return the required headings concisely.")
    if phase in ("P2", "M2"):
        note = out / "cycle-2" / "decision.md"
        if note.is_file():
            sections.append("User clarification after the second investigation\n" + note.read_text())
    attachments = [(name, report_path(out, name).read_text()) for name in method.NEEDS[phase]]
    if phase == "I2":
        for suffix in ["diff", "untracked", "checks"]:
            name = "M1." + suffix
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
    if phase == "M2" and failed:
        raise RuntimeError("Final checks failed. No third cycle.")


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
            "-c", "commit.gpgsign=false", "commit", "-qm", "SMoA · verified result of both cycles")
        emit("commit", commit=git(repo, "rev-parse", "HEAD").strip())


def validate_run(cfg, mode):
    supervision.validate(cfg, PHASES)
    if set(cfg["sequence"]) != set(PHASES):
        raise ValueError("All six phases are required: I1, P1, M1, I2, P2, M2")

    def valid_cmd(cmd):
        return isinstance(cmd,list) and cmd and all(isinstance(s,str) and s for s in cmd)

    if mode != "probe" and (not cfg["checks"] or not all(map(valid_cmd,cfg["checks"]))):
        raise ValueError("Specify at least one check command")
    aliases = set(cfg["sequence"].values()) | set(cfg.get("fallbacks", {}).values())
    for key in aliases:
        p = cfg["profiles"][key]
        if p["engine"] not in ["unsloth","omlx","dwarfstar"] or not valid_cmd(p["start"]):
            raise ValueError("Invalid profile")
        supervision.context_window(p)
        if not 1024 <= p["port"] <= 65535 or not p["model"]:
            raise ValueError("Invalid port or ID")
        if p["engine"] == "unsloth" and not p.get("studio_model_path"):
            raise ValueError("Specify studio_model_path for loading before OpenCode")
        if p["engine"] == "omlx":
            p["omlx_check_residency"] = True
        if p.get("key_env") and not os.getenv(p["key_env"]):
            raise ValueError("Missing variable "+p["key_env"])
        if mode == "run" and "/" not in p["opencode_model"]:
            raise ValueError("Specify provider/model for OpenCode")


def assert_idle(cfg):
    if any(occupied(port) for port in {p["port"] for p in cfg["profiles"].values()}):
        raise RuntimeError("A configured port is still active. Another server will not be started.")


@contextlib.contextmanager
def service(cfg, alias, prefix, out, emit, mode):
    """No retry can begin until both the process group and ports are clear."""
    p = cfg["profiles"][alias]
    if mode != "demo":
        thermal.wait_until_cool(cfg.get("thermal_timeout", 300), emit)
    assert_idle(cfg)
    with (out / (prefix+".server.log")).open("wb") as stream:
        proc = sp.Popen(p["start"], stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT,
                        cwd=p.get("cwd",str(out)), start_new_session=True)
        try:
            emit("start", alias=alias, engine=p["engine"], pid=proc.pid)
            try:
                activate(p,proc,cfg.get("load_timeout",600),supervise=mode=="run")
            except (TimeoutError, ConnectionError, http.client.RemoteDisconnected) as exc:
                if mode != "run":
                    raise
                raise supervision.Retryable("startup_failed") from exc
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
        code, text = job(argv,repo,cfg.get("agent_timeout",1800),log,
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
    status = dict(mode=mode, state="running", completed=[], retries=0, checks={})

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
        validate_run(cfg,mode)
        assert_idle(cfg)
        repo = base = None
        if mode != "probe":
            if not isinstance(cfg.get("brief"),str) or not cfg["brief"].strip():
                raise ValueError("Initial prompt missing")
            repo, base = provision(cfg, out, mode=="demo")
            save(out/"request.md", cfg["brief"])
            emit("baseline", commit=base)
        for phase in PHASES:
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
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode",required=True)
    installer.add_command(modes)
    discovery.add_command(modes)
    for mode in ("demo","probe","run"):
        p=modes.add_parser(mode)
        p.add_argument("--out",type=Path,help="New directory outside the project")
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
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode=="install":
        return installer.main(args)
    if args.mode=="discover":
        return discovery.main(args)
    if args.mode in ("run","probe") and not args.config.is_file():
        raise ValueError("Configuration missing. Run install or specify the path to mac.json")
    if args.out:
        out=args.out.resolve()
        out.mkdir(parents=True,exist_ok=False)
    else:
        out=Path(tempfile.mkdtemp(prefix="smoa-")).resolve()
    print("Working directory",out,flush=True)
    if args.mode=="demo":
        cfg=demo_config(out,args.fault)
    else:
        raw=args.config.read_text()
        cfg=json.loads(raw)
        if "CHANGE_" in json.dumps(cfg["profiles"]) or (
                args.mode=="run" and "CHANGE_" in cfg["repository"]):
            raise ValueError("Example configuration incomplete")
        if args.mode=="run":
            if args.review_second and (args.prompt_file=="-" or not sys.stdin.isatty()):
                raise ValueError("For --review-second, use a terminal and provide the prompt as text or a file")
            cfg["brief"]=resolve_brief(cfg,args.prompt,args.prompt_file)
            cfg["review_second"]=args.review_second
    # One lock shared by supervisor runs for the same user.
    lock_dir=Path.home()/".cache"/"smoa" if args.mode!="demo" else out
    lock_dir.mkdir(parents=True,exist_ok=True)
    with (lock_dir/"coordinator.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another SMoA run is already active") from None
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
        sys.exit(f"SMoA stopped. {exc}")
