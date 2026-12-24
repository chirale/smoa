"""Discovery locale. Nessuna shell, rete o inferenza. Nessuna riga di history nei file."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys

import history_hints
import local_providers
import model_inventory

BIN = {"unsloth":"unsloth", "omlx":"omlx", "dwarfstar":"ds4-server", "opencode":"opencode"}
FAMILIES = {
    "U_MG15": ("museglimmer15", "glimmer15", "mg15"),
    "D_M5N": ("mistral5nano", "nemochonknano", "m5n"),
    "X_I2M": ("inkling2mini", "i2m"),
    "X_G4": ("gemma4", "g4"),
    "U_QCN": ("qwen3codernext", "qwencodernext", "qcn"),
}


def add_command(modes):
    p = modes.add_parser("discover", help="Genera mac.json localmente senza avviare servizi")
    add_sources(p)
    p.add_argument("--out", type=Path, default=Path("mac.json"), help="File nuovo, predefinito mac.json")
    p.add_argument("--inventory-only", action="store_true", help="Stampa solo il resoconto JSON senza creare file")


def add_sources(p):
    p.add_argument("--repo", type=Path, help="Directory del repository Git")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--history", action="append", type=Path, help="Autorizza solo il file indicato, ripetibile")
    g.add_argument("--with-history", action="store_true", help="Autorizza la history locale per questa esecuzione")
    g.add_argument("--no-history", action="store_true", help="Solo rilevamento automatico, senza history")
    p.add_argument("--models", action="append", type=Path, default=[], help="Radice aggiuntiva dei pesi, ripetibile")
    p.add_argument("--opencode-config", action="append", type=Path, help="Configurazione alternativa JSON/JSONC")
    p.add_argument("--bin", action="append", default=[], metavar="SERVIZIO=ESEGUIBILE", help="Eseguibile esplicito")
    p.add_argument("--select", action="append", default=[], metavar="PROFILO=PERCORSO", help="Vincola i pesi a un profilo")
    p.add_argument("--route", action="append", default=[], metavar="PROFILO=PROVIDER/MODELLO", help="Scegli una rotta locale OpenCode")
    p.add_argument("--check", action="append", default=[], help="Comando di test esplicito senza shell, ripetibile")



def choose_sources(args):
    """Una scelta per invocazione. Né il programma né il report salvano un permesso."""
    if args.history or args.with_history or args.no_history:
        return True
    args.no_history = True
    if not sys.stdin.isatty():
        return True
    print(
        "\nCome vuoi che SMoA rilevi i servizi e i modelli locali?\n\n"
        "  1  Rilevamento automatico senza leggere la cronologia [Invio]\n"
        "     Cerca eseguibili, configurazioni OpenCode e file dei modelli.\n"
        "  2  Consenti anche la lettura della cronologia per questa volta\n"
        "     Cerca in zsh e bash gli avvii di Unsloth Studio, oMLX, DwarfStar e OpenCode.\n"
        "     Può salvare percorsi, porte e ID dei modelli. Non copia le righe originali.\n"
        "  0  Annulla\n\n"
        "Tutto avviene in locale. Nessun comando della cronologia verrà eseguito.",
        file=sys.stderr,
    )
    while True:
        print("Scelta [1] > ", end="", file=sys.stderr, flush=True)
        try:
            choice = input().strip()
        except EOFError:
            print("\nOperazione annullata.",file=sys.stderr)
            return False
        if choice in ("", "1", "2"):
            args.no_history = choice != "2"
            args.with_history = choice == "2"
            return True
        if choice == "0":
            print("Operazione annullata.", file=sys.stderr)
            return False
        print("Scegli 1, 2 oppure 0.", file=sys.stderr)


def history_sources(args, home):
    # Difesa anche per chi chiama discover() direttamente senza wizard.
    if args.no_history or not (args.history or args.with_history):
        return [], []
    files = [abs_path(f) for f in args.history] if args.history else default_history(home)
    if args.history and any(not regular(f) or f.is_symlink() for f in files):
        raise ValueError("File di cronologia mancante o non regolare")
    return files, history_hints.collect(files, home)


def pairs(items, allowed):
    result = {}
    for value in items:
        key, sep, val = value.partition("=")
        if not sep or not val or key not in allowed or key in result:
            raise ValueError("Assegnazione non valida o duplicata. Valori ammessi " + ", ".join(allowed))
        result[key] = val
    return result


def abs_path(x):
    return Path(os.path.abspath(Path(x).expanduser()))


def regular(path):
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except OSError:
        return False


def default_history(home):
    files = [home/".bash_history", home/".zsh_history"]
    if os.getenv("HISTFILE"):
        files.append(abs_path(os.environ["HISTFILE"]))
    for folder in (home/".zsh_sessions",home/".bash_sessions"):
        if folder.is_dir():
            files.extend(folder.glob("*.history"))
    def stamp(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0
    return sorted({f for f in files if regular(f)}, key=stamp)[-40:]


def omlx_settings(home):
    f = home/".omlx"/"settings.json"
    if not regular(f) or f.stat().st_size>4_000_000:
        return []
    try:
        cfg = json.loads(f.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        return []
    if not isinstance(cfg,dict):
        return []
    dirs = []
    for group in (cfg, cfg.get("model"), cfg.get("models")):
        if not isinstance(group,dict):
            continue
        paths = group.get("model_dirs",[])
        for val in ([group.get("model_dir")] + (paths if isinstance(paths,list) else [])):
            if isinstance(val,str) and val.startswith(("/","~/")):
                dirs.append(abs_path(val))
    return list(dict.fromkeys(dirs))


def binary(engine, home, overrides):
    name = BIN[engine]
    if engine in overrides:
        candidate = abs_path(overrides[engine])
        if not regular(candidate) or not os.access(candidate,os.X_OK):
            raise ValueError(f"--bin {engine} richiede un file eseguibile")
        return str(candidate)
    # La cronologia non può decidere quale eseguibile lanciare in una successiva run.
    places = [Path(p) for p in os.get_exec_path() if Path(p).is_absolute()]
    places += [Path("/opt/homebrew/bin"),Path("/usr/local/bin"),home/".local/bin",home/".opencode/bin"]
    for folder in places:
        p = folder/name
        if regular(p) and os.access(p,os.X_OK):
            return str(p)
    return None


def key(text):
    return re.sub("[^a-z0-9]", "", text.lower())


def belongs(alias, names):
    for text in names:
        slug = key(text)
        for tag in FAMILIES[alias]:
            if slug == tag or slug == key(alias) or (len(tag)>4 and tag in slug):
                return True
    return False


def names(m):
    return [m["name"],Path(m["path"]).name,Path(m["path"]).stem,*m["aliases"]]


def oc_key(route):
    return route["provider"]+"/"+route["model"]


def exact(m, route):
    # Le corrispondenze esatte distinguono varianti quantizzate della stessa famiglia.
    ids = {x.casefold() for x in names(m) if x}
    ids |= {str(m["path"]).casefold()}
    return route["server_id"].casefold() in ids


def pick(items):
    return items[0] if len(items)==1 else None


def choose(alias, engine, weights, routes, hints, chosen, binding):
    """Una variante ambigua non è risolta per dimensione, mtime o frequenza d'uso."""
    ports = {h["port"] for h in hints if h.get("port",0)>=1024 and h["engine"]==engine}
    available = [r for r in routes if r["engine"]==engine or (
        r["engine"] is None and r["port"] in ports)]
    if binding:
        available = [r for r in routes if oc_key(r)==binding and r["engine"] in (None,engine)]
    pool = [m for m in weights if m["complete"] and (m["format"]=="gguf" or engine!="dwarfstar")]
    if chosen:
        pool = [m for m in pool if Path(m["path"]) == abs_path(chosen)]
    else:
        pool = [m for m in pool if belongs(alias,names(m)) or any(
            exact(m,r) and (binding or belongs(alias,[r["model"],r["server_id"]])) for r in available)]
    if not binding:
        available = [r for r in available if belongs(alias,[r["model"],r["server_id"]])
                     or any(exact(m,r) for m in pool)]
    # Non associare automaticamente varianti diverse se gli ID includono dettagli di quantizzazione.
    matches = [(m,r) for m in pool for r in available if exact(m,r)]
    if len(matches)==1:
        return *matches[0],pool,available,"id"
    m,r = pick(pool),pick(available)
    if m and r:
        if chosen and binding:
            return m,r,pool,available,"manuale"
        naked = {key(t) for t in (*FAMILIES[alias],alias)}
        if any(key(s.rsplit("/",1)[-1]) in naked for s in [r["server_id"]]):
            return m,r,pool,available,"famiglia"
        # Una coppia plausibile ma non dimostrata richiede --select e --route.
        return m,None,pool,available,"da confermare"
    return m,r,pool,available,"incompleto"


def discover_checks(repo, options):
    if options:
        cmds = [shlex.split(s) for s in options]
        if not all(cmd and cmd[0] for cmd in cmds):
            raise ValueError("Comando di test vuoto")
        return cmds
    if (repo/"pytest.ini").is_file() or (repo/"conftest.py").is_file() or (
            (repo/"tests").is_dir() and any((repo/"tests").glob("test_*.py"))):
        return [["python3","-m","pytest","-q"]]
    return []


def repo_root(path):
    path = abs_path(path)
    if not path.is_dir():
        raise ValueError("--repo deve essere una directory esistente")
    return next((d for d in (path,*path.parents) if (d/".git").exists()),path)


def allowed_root(d, home):
    # Non estendere implicitamente la ricerca a un intero volume o account.
    try:
        target=d.resolve()
        return (target != home.resolve() and target not in home.resolve().parents
                and target not in (Path('/Volumes'),Path('/Users')) and
                not (target.parent == Path('/Volumes') and target.is_dir()))
    except (OSError,RuntimeError):
        return False


def discover(args):
    home = Path.home()
    repo = repo_root(args.repo or Path.cwd())
    chosen = pairs(args.select,FAMILIES)
    bindings = pairs(args.route,FAMILIES)
    overrides = pairs(args.bin,BIN)
    bins = {engine:binary(engine,home,overrides) for engine in BIN}
    hist, hints = history_sources(args, home)
    configs = ([abs_path(f) for f in args.opencode_config] if args.opencode_config
               else local_providers.config_files(home,repo))
    if args.opencode_config and any(not regular(f) for f in configs):
        raise ValueError("File di configurazione OpenCode mancante o non regolare")
    routes = local_providers.read(configs, compatible_only=True)
    roots = list(model_inventory.default_roots(home))
    mlx = [*model_inventory.default_roots(home, omlx_only=True), *omlx_settings(home)]
    for h in hints:
        if h["engine"]=="omlx" and h.get("model_dir"):
            mlx.append(Path(h["model_dir"]))
        if h.get("model_path"):
            p=Path(h["model_path"])
            if p.is_dir() or p.suffix.lower()==".gguf":
                roots.append(p)
    roots.extend(mlx)
    ds_roots=set()
    if bins["dwarfstar"]:
        base=Path(bins["dwarfstar"]).resolve().parent
        if base.name not in ("bin","sbin") and allowed_root(base, home):
            ds_roots.add(base)
    for h in hints:
        if h["engine"]=="dwarfstar" and h.get("cwd"):
            base=Path(h["cwd"])
            if allowed_root(base,home) and base.is_dir():
                ds_roots.add(base)
    for base in sorted(ds_roots):
        roots.extend([base/"models",base/"gguf",*base.glob("*.gguf")])
    roots.extend(abs_path(p) for p in [*args.models,*chosen.values()])
    roots=list(dict.fromkeys(abs_path(d) for d in roots if allowed_root(d,home) and d.exists()))
    weights=model_inventory.scan(roots)
    observed={h["model_id"] for h in hints if h.get("model_id")}
    used_routes=sorted({oc_key(r) for r in routes if oc_key(r) in observed or r["server_id"] in observed})
    cfg=json.loads(Path(__file__).with_name("mac.example.json").read_text())
    cfg.update(repository=str(repo),checks=discover_checks(repo,args.check))
    report={"history_mode":"esplicita" if args.history else ("inclusa" if args.with_history else "esclusa"),
            "history_files":len(hist),"matches_by_service":dict(Counter(h["engine"] for h in hints)),
            "binaries":bins,"binary_hints":{},"roots":[str(r) for r in roots],
            "models":weights,"local_providers":routes,"routes_seen_in_history":used_routes,"profiles":{},"missing":[]}
    if not (repo/".git").exists():
        report["missing"].append("Specifica il repository Git con --repo")
        cfg["repository"]="CHANGE_REPOSITORY"
    if not cfg["checks"]:
        report["missing"].append("Specifica il comando di verifica con --check")
    if not bins["opencode"]:
        report["missing"].append("Eseguibile OpenCode mancante. Usa --bin opencode=PERCORSO")
    for engine in BIN:
        if not bins[engine]:
            alternatives = {h["exe"] for h in hints if h["engine"]==engine and h.get("exe")
                            and Path(h["exe"]).is_absolute() and regular(Path(h["exe"]))}
            if alternatives:
                report["binary_hints"][engine]=sorted(alternatives)

    for alias,p in cfg["profiles"].items():
        engine = p["engine"]
        m,r,models,possible,match = choose(alias,engine,weights,routes,hints,chosen.get(alias),bindings.get(alias))
        info=report["profiles"][alias]={
            "match":match,"candidates":[x["path"] for x in models],
            "routes":[oc_key(x) for x in possible],"missing":[]}
        missing = info["missing"]
        if m:
            info["selected"]=m["path"]
            info["path_seen_in_history"]=any(h.get("model_path")==m["path"] for h in hints)
        else:
            missing.append(f"Pesi assenti o ambigui. Usa --select {alias}=PERCORSO")
        if not r:
            missing.append(f"Rotta assente o ambigua. Controlla OpenCode o usa --route {alias}=PROVIDER/MODELLO")
        if not bins[engine]:
            missing.append(f"Eseguibile mancante. Usa --bin {engine}=PERCORSO")
        seen=[h for h in reversed(hints) if h["engine"]==engine]
        recent = next((h["port"] for h in seen if h.get("port",0)>=1024),None)
        port = r["port"] if r else recent or p["port"]
        info["port_source"] = "OpenCode" if r else ("history" if recent else "default")
        if recent and r and port!=recent:
            info["history_port"]=recent
        p["port"]=port
        if r:
            p.update(model=r["server_id"],opencode_model=oc_key(r))
        else:
            p["model"]=p["opencode_model"]="CHANGE_ROUTE_"+alias
        p["opencode_bin"]=bins["opencode"] or "CHANGE_OPENCODE_BIN"
        exe=bins[engine] or "CHANGE_BIN_"+engine
        common=["--host","127.0.0.1","--port",str(port)]
        if engine=="unsloth":
            p["start"]=[exe,"studio","-H","127.0.0.1","-p",str(port)]
            if m:
                p["studio_model_path"]=m["path"]
        elif engine=="omlx":
            folder="CHANGE_MLX_DIR_"+alias
            if m:
                path=Path(m["path"])
                options=[d for d in reversed(mlx) if path!=d and path.is_relative_to(d)
                         and len(path.relative_to(d).parts)<=2 and allowed_root(d,home)]
                folder=str(next((d for d in options if r and path.relative_to(d).as_posix()==r["server_id"]),
                                options[0] if options else path.parent))
            p["start"]=[exe,"serve","--headless",*common,"--model-dir",folder]
        else:
            context=next((h["ctx"] for h in seen if h.get("ctx") and m and
                         h.get("model_path")==m["path"] and 512<=h["ctx"]<=131072),8192)
            if bins[engine]:
                p["cwd"]=str(Path(exe).resolve().parent)
            p["start"]=[exe,"-m",m["path"] if m else "CHANGE_GGUF",*common,"--ctx",str(context)]
    report["required_env"] = sorted({p["key_env"] for p in cfg["profiles"].values() if p.get("key_env")})
    report["env_missing"] = [k for k in report["required_env"] if not os.getenv(k)]
    report["configured"] = (not report["missing"] and all(not row["missing"] for row in report["profiles"].values()))
    return cfg,report


def write_exclusive(path, content):
    # Permessi privati. Una configurazione precedente o un link non vengono sostituiti.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as file:
        json.dump(content,file,ensure_ascii=False,indent=2)
        file.write("\n")


def main(args):
    if not args.inventory_only:
        target=abs_path(args.out)
        details=target.with_name(target.stem+".discovery.json")
        if any(os.path.lexists(p) for p in (target,details)):
            raise ValueError("File già presente. Scegli un nome nuovo con --out")
    if not choose_sources(args):
        return
    cfg,report=discover(args)
    if args.inventory_only:
        print(json.dumps(report,indent=2,ensure_ascii=False))
        return
    publish(target,details,cfg,report)


def publish(target,details,cfg,report):
    target.parent.mkdir(parents=True,exist_ok=True)
    write_exclusive(target,cfg)
    write_exclusive(details,report)
    print("Cronologia",report["history_mode"],"· File individuati",report["history_files"])
    print("Eseguibili trovati", ", ".join(BIN[exe] for exe,path in report["binaries"].items() if path) or "nessuno")
    print(f"{len(report['models'])} modelli o varianti su disco · {len(report['local_providers'])} rotte locali")
    for name,row in report["profiles"].items():
        print(f"{name}  " + (" | ".join(row["missing"]) or cfg["profiles"][name]["opencode_model"]))
    for item in report["missing"]:
        print(item)
    if report["env_missing"]:
        print("Variabili da impostare per il collaudo", ", ".join(report["env_missing"]))
    print("Configurazione generata" if report["configured"] else "Bozza incompleta",target)
    print("Inventario e diagnosi",details)
    if report["configured"]:
        print("Nessun servizio avviato. Verifica i profili con probe.")
    else:
        print("Nessun servizio avviato. Completa le voci indicate prima del collaudo.")
