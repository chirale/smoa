"""Installazione locale per utente, senza modifiche alla shell o ai servizi."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

import discovery

VERSION = "0.4"
SOURCE = Path(__file__).resolve().parent
FILES = (
    "smoa.py", "installer.py", "method.py", "demo.py", "opencode_client.py",
    "runtime_profiles.py", "discovery.py", "local_providers.py", "model_inventory.py",
    "history_hints.py", "mac.example.json", "README.md", "quadranti.svg", "LICENSE",
)


def config_path():
    return Path.home()/".config"/"smoa"/"mac.json"


def add_command(modes):
    p = modes.add_parser("install",help="Installa SMoA per questo utente e genera la configurazione")
    discovery.add_sources(p)


def ask_repo():
    """Se non c'è ancora un progetto, l'inventario funziona anche senza."""
    cwd = discovery.repo_root(Path.cwd())
    if (cwd/".git").exists() or not sys.stdin.isatty():
        return cwd
    while True:
        print("Cartella del progetto Git [Invio per scegliere più avanti] > ",
              end="", file=sys.stderr, flush=True)
        try:
            path = input().strip()
        except EOFError:
            return cwd
        if not path:
            return cwd
        if len(path)>1 and path[0]==path[-1] and path[0] in ("'", '"'):
            path=path[1:-1]
        repo=discovery.abs_path(path.replace("\\ ", " "))
        if repo.is_dir() and (discovery.repo_root(repo)/".git").exists():
            return discovery.repo_root(repo)
        print("Repository Git non trovato. Indica una cartella esistente oppure premi Invio.",
              file=sys.stderr)


def locations():
    local=Path.home()/".local"
    return local/"share"/"smoa"/VERSION, local/"bin"/"smoa"


def launcher_body(dest):
    # Interprete e percorso fissati all'installazione, senza rileggere la history.
    return ("#!/bin/sh\nexec "+shlex.quote(sys.executable)+" -B "+
            shlex.quote(str(dest/"smoa.py"))+' "$@"\n').encode()


def check_existing(dest, launcher):
    if os.path.lexists(launcher) and (
            launcher.is_symlink() or not launcher.is_file()
            or launcher.read_bytes()!=launcher_body(dest)):
        raise ValueError(f"{launcher} esiste già con contenuto diverso. Nessuna modifica.")
    if os.path.lexists(dest) and (
            dest.is_symlink() or not dest.is_dir() or any(
                (dest/f).is_symlink() or not (dest/f).is_file()
                or (dest/f).read_bytes()!=(SOURCE/f).read_bytes() for f in FILES)):
        raise ValueError(f"{dest} contiene già un'altra installazione. Nessuna modifica.")


def install_program(dest, launcher):
    dest.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    launcher.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            tree = Path(tmp)/"smoa"
            tree.mkdir(mode=0o700)
            for name in FILES:
                shutil.copyfile(SOURCE/name,tree/name)
            tree.rename(dest)
    if not launcher.exists():
        with launcher.open("xb") as fp:
            fp.write(launcher_body(dest))
        launcher.chmod(0o700)


def main(args):
    if sys.version_info<(3,11):
        raise ValueError("È richiesto Python 3.11 o successivo")
    dest, launcher = locations()
    target = config_path()
    details = target.with_name("mac.discovery.json")
    check_existing(dest,launcher)
    print(f"SMoA {VERSION} · Installazione per l'utente corrente",file=sys.stderr)
    print(f"Comando   {launcher}\nProfilo   {target}",file=sys.stderr)
    if os.path.lexists(target):
        if not target.is_file() or target.is_symlink():
            raise ValueError("Percorso di configurazione non valido. Nessun file sostituito.")
        install_program(dest,launcher)
        print("Profilo esistente conservato. Nessuna ricerca o lettura della cronologia.")
    else:
        if os.path.lexists(details):
            raise ValueError(f"{details} esiste già. Nessun file sostituito.")
        if not discovery.choose_sources(args):
            return
        if args.repo is None:
            args.repo=ask_repo()
        cfg,report=discovery.discover(args)
        install_program(dest,launcher)
        discovery.publish(target,details,cfg,report)
    available = shutil.which("smoa")
    name = "smoa" if available and Path(available).resolve()==launcher.resolve() else shlex.quote(str(launcher))
    print("SMoA installato. Guida disponibile con",name,"--help")
