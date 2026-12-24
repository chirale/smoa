#!/usr/bin/env python3
"""SMoA 0.4. Supervisore POSIX per due cicli IPM, senza un LLM di controllo."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import http.client
import json
import os
from pathlib import Path
import signal
import socket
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
    proc.poll()  # raccoglie il figlio terminato prima di controllare il gruppo
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    return True


def stop(proc, grace):
    # Soltanto gruppi creati da noi con start_new_session. Mai kill per nome o porta.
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
        raise RuntimeError("Il gruppo di processi è ancora attivo. Passaggio interrotto.")


def job(argv, repo, timeout, log, stdin=None):
    """Esegue un client o una verifica con un proprio gruppo e scadenza."""
    with log.open("ab") as err:
        proc = sp.Popen(argv, cwd=repo, stdin=sp.PIPE if stdin is not None else sp.DEVNULL,
                        stdout=sp.PIPE, stderr=err, start_new_session=True)
        try:
            stdout, _ = proc.communicate(stdin, timeout=timeout)
            return proc.returncode, stdout.decode("utf-8", "replace")
        except sp.TimeoutExpired:
            raise TimeoutError(f"Tempo scaduto per {Path(argv[0]).name}") from None
        finally:
            stop(proc, 3)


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
            raise ConnectionError("Server in inizializzazione")
        if not 200 <= response.status < 300:
            raise RuntimeError(f"{path} ha restituito HTTP {response.status}")
        raw = response.read(4_000_000)
        return json.loads(raw) if raw else {}
    finally:
        con.close()


def check_models(p, catalog, after):
    models = catalog["data"]
    matches = [m for m in models if m.get("id") == p["model"]]
    if not matches:
        raise RuntimeError("ID del modello assente dal catalogo locale")
    if any(m.get("loaded") is True and m.get("id") != p["model"] for m in models):
        raise RuntimeError("Il server segnala un altro modello già caricato")
    if after and matches[0].get("loaded") is False:
        raise RuntimeError("Il modello richiesto non risulta caricato")


def activate(p, proc, seconds):
    end = time.monotonic() + seconds
    def left():
        rem = end - time.monotonic()
        if rem <= 0:
            raise TimeoutError("Avvio o caricamento fuori tempo massimo")
        if proc.poll() is not None:
            raise RuntimeError("Il processo server è terminato durante l'avvio")
        return rem

    # Nessun prompt di riscaldamento. Il supervisore parla solo con le API di gestione.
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
    # DwarfStar riceve il GGUF all'avvio. Il catalogo descrive il profilo attivo.
    check_models(p, api(p, "/v1/models", left()), True)
    left()


def git(repo, *args):
    return sp.check_output(["git", *args], cwd=repo, timeout=120).decode("utf-8","replace")


def snapshot(repo, base):
    diff = git(repo, "diff", "--no-ext-diff", "--no-textconv", base, "--")
    others = git(repo, "ls-files", "--others", "--exclude-standard")
    return diff, others


def excerpt(s, limit=7000):
    if len(s) <= limit:
        return s
    return s[:limit//2] + "\n[estratto abbreviato, verifica nel repository]\n" + s[-limit//2:]


def report_path(out, phase):
    name = {"I":"investigation.md", "P":"plan.md", "M":"maker.md"}[phase[0]]
    return out / ("cycle-" + phase[1]) / name


def request(out, phase, brief):
    sections = [method.instruction(phase), "Richiesta iniziale\n" + brief]
    if phase in ("P2", "M2"):
        note = out / "cycle-2" / "decision.md"
        if note.is_file():
            sections.append("Precisazione dell'utente dopo la seconda indagine\n" + note.read_text())
    for name in method.NEEDS[phase]:
        # Il documento precedente passa intero. I file grezzi vanno solo alla review.
        sections.append(name + "\n" + report_path(out, name).read_text())
    if phase == "I2":
        for suffix in ["diff", "untracked", "checks"]:
            name = "M1." + suffix
            sections.append(name+"\n"+excerpt((out/name).read_text()))
    return "\n\n".join(sections)


def optional_review(out, emit):
    """Punto di intervento opzionale con i motori di inferenza già spenti."""
    report = report_path(out, "I2")
    print(f"\n{report}\n{report.read_text()}")
    try:
        note = input("Indicazione per P2 e M2, Invio per delegare, Ctrl+C per fermare > ").strip()
    except EOFError:
        raise RuntimeError("Revisione richiesta senza terminale di input") from None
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
        text = input("Prompt iniziale > ")
    else:
        text = sys.stdin.read()
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        raise ValueError("Il prompt iniziale deve contenere testo valido")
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
            raise ValueError("Scegli una directory di esecuzione esterna al repository")
        git(out, "clone", "--no-local", "--quiet", "--", str(source), str(repo))
        git(repo, "remote", "remove", "origin")
    return repo, git(repo, "rev-parse", "HEAD").strip()


def check_stage(cfg, repo, out, phase, base, emit):
    diff, others = snapshot(repo, base)
    save(out/(phase+".diff"), diff)
    save(out/(phase+".untracked"), others)
    failed = 0
    results = []
    for i, argv in enumerate(cfg["checks"],1):
        err = out/f"{phase}-test-{i}.log"
        status, stdout = job(argv,repo,cfg.get("test_timeout",300),err)
        results.append(f"Verifica {i}, exit {status}\n{stdout}\n{err.read_text(errors='replace')}")
        failed += int(status != 0)
    save(out/(phase+".checks"), "\n".join(results))
    emit("checks", failed=failed, total=len(results))
    if (diff, others) != snapshot(repo, base):
        raise RuntimeError("I test hanno modificato i file di lavoro. Verifica necessaria.")
    if phase == "M2" and failed:
        raise RuntimeError("Verifiche finali fallite. Nessun terzo ciclo.")


def commit_result(repo, paths, emit):
    """Solo file esplicitamente autorizzati, nel clone privato e dopo i test."""
    if not paths:
        return
    if not isinstance(paths, list) or not all(isinstance(s, str) and s and
            not Path(s).is_absolute() and ".." not in Path(s).parts and
            s != "." and not (repo/s).is_dir() for s in paths):
        raise ValueError("commit_paths deve contenere solo percorsi relativi di singoli file")
    git(repo, "--literal-pathspecs", "add", "--", *paths)
    if git(repo, "diff", "--name-only") or git(repo, "ls-files", "--others", "--exclude-standard"):
        raise RuntimeError("Modifiche oltre commit_paths. Il clone resta disponibile senza commit.")
    if git(repo, "diff", "--cached", "--name-only", "-z"):
        staged = set(git(repo, "diff", "--cached", "--no-renames", "--name-only", "-z").strip("\0").split("\0"))
        if not staged.issubset(set(paths)):
            raise RuntimeError("Indice con modifiche oltre commit_paths")
        git(repo, "-c", "user.name=SMoA", "-c", "user.email=smoa@localhost",
            "-c", "commit.gpgsign=false", "commit", "-qm", "SMoA · risultato verificato dei due cicli")
        emit("commit", commit=git(repo, "rev-parse", "HEAD").strip())


def run(cfg, out, mode):
    simulation, probe = mode=="demo", mode=="probe"
    profiles = cfg["profiles"]
    steps = cfg["sequence"]
    if set(steps) != set(PHASES):
        raise ValueError("Servono le sei fasi I1, P1, M1, I2, P2, M2")
    def valid_cmd(cmd):
        return isinstance(cmd,list) and cmd and all(isinstance(s,str) and s for s in cmd)
    if not probe and (not cfg["checks"] or not all(map(valid_cmd,cfg["checks"]))):
        raise ValueError("Specificare almeno un comando di verifica")
    for key in steps.values():
        p = profiles[key]
        if p["engine"] not in ["unsloth","omlx","dwarfstar"] or not valid_cmd(p["start"]):
            raise ValueError("Profilo non valido")
        if not 1024 <= p["port"] <= 65535 or not p["model"]:
            raise ValueError("Porta o ID non valido")
        if p["engine"] == "unsloth" and not p.get("studio_model_path"):
            raise ValueError("Specifica studio_model_path per il caricamento prima di OpenCode")
        if p["engine"] == "omlx":
            p["omlx_check_residency"] = True
        if p.get("key_env") and not os.getenv(p["key_env"]):
            raise ValueError("Variabile mancante "+p["key_env"])
        if not simulation and not probe and "/" not in p["opencode_model"]:
            raise ValueError("Specificare provider/modello per OpenCode")
    ports = {p["port"] for p in profiles.values()}
    def assert_idle():
        if any(occupied(port) for port in ports):
            raise RuntimeError("Una porta configurata è ancora attiva. Non avvio un altro server.")

    phase = None
    t0 = time.monotonic()
    def emit(event, **kw):
        row = dict(seconds=round(time.monotonic()-t0,3),phase=phase,event=event,**kw)
        with (out/"events.jsonl").open("a") as fp:
            fp.write(json.dumps(row)+"\n")
        print(f"{row['seconds']:7.2f}s  {phase or '--'}  {event}  {kw}", flush=True)

    try:
        assert_idle()
        if not probe:
            if not isinstance(cfg.get("brief"),str) or not cfg["brief"].strip():
                raise ValueError("Prompt iniziale assente")
            repo, base = provision(cfg, out, simulation)
            save(out/"request.md", cfg["brief"])
            emit("baseline", commit=base)
        for phase in PHASES:
            alias = steps[phase]
            p = profiles[alias]
            if not probe:
                prompt = request(out, phase, cfg["brief"])
                emit("assignment", quadrants=method.QUADRANTS[phase[0]], prompt_chars=len(prompt))
                before = snapshot(repo, base)
                argv = DEMO+["agent",phase] if simulation else opencode_client.command(p,phase,prompt)
            assert_idle()
            with (out/(phase+".server.log")).open("wb") as stream:
                proc = sp.Popen(p["start"], stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT,
                                cwd=p.get("cwd",str(out)), start_new_session=True)
                try:
                    emit("start", alias=alias, engine=p["engine"], pid=proc.pid)
                    activate(p,proc,cfg.get("load_timeout",600))
                    emit("ready", alias=alias)
                    if not probe:
                        code, text = job(argv,repo,cfg.get("agent_timeout",1800),out/(phase+".client.log"),
                                         prompt.encode() if simulation else None)
                        if code or proc.poll() is not None:
                            raise RuntimeError(f"Client o server terminato in errore. Exit client {code}.")
                        result = text.strip() if simulation else opencode_client.parse(text)
                        try:
                            method.validate(phase,result)
                        except ValueError:
                            save(out/(phase+".incomplete.md"),result+"\n")
                            raise
                        if phase[0]!="M" and snapshot(repo, base)!=before:
                            raise RuntimeError("Modifica inattesa del repository in fase di sola lettura")
                        report = report_path(out,phase)
                        report.parent.mkdir(exist_ok=True)
                        save(report,result+"\n")
                        emit("artifact", name=str(report.relative_to(out)))
                finally:
                    stop(proc,cfg.get("stop_timeout",20))
                    assert_idle()
                    emit("stopped", alias=alias)
            if not probe and phase == "I2" and cfg.get("review_second") is True:
                optional_review(out, emit)
            if not probe and phase.startswith("M"):
                check_stage(cfg,repo,out,phase,base,emit)
            emit("completed")
        if not probe:
            commit_result(repo, cfg.get("commit_paths"), emit)
        emit("finished", mode=mode)
    except BaseException as exc:
        emit("blocked", reason=type(exc).__name__)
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
            save(marker, "Simulazione offline")
            os.environ.setdefault("SMOA_DEMO_KEY","local-simulation")
            profiles[key].update(studio_model_path=str(marker.resolve()),key_env="SMOA_DEMO_KEY")
    return dict(profiles=profiles,sequence=DEFAULT.copy(),checks=[DEMO+["check"]],
                brief="Conservare duration=0 nei due esportatori. Omettere null e campo assente.",
                commit_paths=["mapper.py"], load_timeout=1.5 if fault=="never" else 10,stop_timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode",required=True)
    installer.add_command(modes)
    discovery.add_command(modes)
    for mode in ("demo","probe","run"):
        p=modes.add_parser(mode)
        p.add_argument("--out",type=Path,help="Directory nuova, esterna al progetto")
        if mode=="demo":
            p.add_argument("--fault", choices=("ok","wrong","never"), default="ok")
        else:
            p.add_argument("config",nargs="?",type=Path,default=installer.config_path(),
                           help="File JSON locale, predefinito ~/.config/smoa/mac.json")
        if mode=="run":
            group=p.add_mutually_exclusive_group()
            group.add_argument("--prompt",help="Richiesta iniziale")
            group.add_argument("--prompt-file",help="File UTF-8 o - per lo standard input")
            p.add_argument("--review-second",action="store_true",help="Consenti una nota fra I2 e P2")
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode=="install":
        return installer.main(args)
    if args.mode=="discover":
        return discovery.main(args)
    if args.mode in ("run","probe") and not args.config.is_file():
        raise ValueError("Configurazione assente. Esegui install o indica il percorso di mac.json")
    if args.out:
        out=args.out.resolve()
        out.mkdir(parents=True,exist_ok=False)
    else:
        out=Path(tempfile.mkdtemp(prefix="smoa-")).resolve()
    print("Directory di lavoro",out,flush=True)
    if args.mode=="demo":
        cfg=demo_config(out,args.fault)
    else:
        raw=args.config.read_text()
        cfg=json.loads(raw)
        if "CHANGE_" in json.dumps(cfg["profiles"]) or (
                args.mode=="run" and "CHANGE_" in cfg["repository"]):
            raise ValueError("Configurazione di esempio incompleta")
        if args.mode=="run":
            if args.review_second and (args.prompt_file=="-" or not sys.stdin.isatty()):
                raise ValueError("Per --review-second usa un terminale e passa il prompt via testo o file")
            cfg["brief"]=resolve_brief(cfg,args.prompt,args.prompt_file)
            cfg["review_second"]=args.review_second
    # Lock unico tra le esecuzioni del supervisore dello stesso utente.
    lock_dir=Path.home()/".cache"/"smoa" if args.mode!="demo" else out
    lock_dir.mkdir(parents=True,exist_ok=True)
    with (lock_dir/"coordinator.lock").open("a") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Un'altra esecuzione SMoA è già attiva") from None
        run(cfg,out,args.mode)


if __name__=="__main__":
    def interrupted(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Esecuzione interrotta")
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,sp.SubprocessError,http.client.HTTPException) as exc:
        sys.exit(f"SMoA interrotto. {exc}")
