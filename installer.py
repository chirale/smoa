"""Local per-user installation without changing the shell or services."""
from __future__ import annotations

import filecmp
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import sys
import tempfile

import discovery
import setup_tools

VERSION = "0.4"
LAUNCHER_CACHE = "launcher-source-v12"
SOURCE = Path(__file__).resolve().parent
FILES = (
    "credential_store.py", "credential_setup.py", "credential_probe.py", "runtime_auth.py", "service_runtime.py",
    "smoa.py", "installer.py", "method.py", "demo.py", "opencode_client.py", "diagnostics.py", "setup_prompt.py", "setup_scaffold.py",
    "setup_validation.py", "setup_tools.py", "launcher_setup.py", "system_card.py", "system_card_html.py", "discovery_summary.py", "omlx_installation.py", "tools/SETUP.md",
    "engine_inventory.py", "ai_inventory.py",
    "runtime_profiles.py", "discovery.py", "local_providers.py", "model_inventory.py", "filegnos_inventory.py", "filegnos_setup.py", "filegnos_recovery.py", "executable_inventory.py",
    "history_hints.py", "path_inventory.py", "supervision.py", "thermal.py", "metal.py", "calibration.py", "calibration_exchange.py", "role_selection.py",
    "model_catalog.py", "models.toml", "mac.example.json", "README.md", "LICENSE",
    "docs/MODELS.md", "docs/ROLE_GUIDE.md", "docs/ARCHITECTURE.md", "docs/CALIBRATION.md", "docs/DIAGNOSTICS.md", "docs/metal-m4-joule-per-token.csv",
    "docs/FILEGNOS.md", "docs/filegnos-benchmark.json",
    "docs/quadrants.svg", "docs/ipm.svg", "docs/ipm-overlay.svg",
    "docs/first-run.svg", "docs/after-calibration.svg",
    "docs/LANDSCAPE.md", "docs/landscape-data.json", "docs/landscape.svg",
    "docs/landscape.png", "docs/landscape.html",
    "docs/research/hermes-notes.md", "docs/research/runtime-notes.md",
    "docs/research/coding-notes.md",
    "docs/example/request.md", "docs/example/M1.checks", "docs/example/M1.diff",
    "docs/example/M2.checks", "docs/example/M2.diff",
    "calibrations/README.md",
    *(str(path.relative_to(SOURCE)).replace("\\", "/") for path in sorted((SOURCE/"calibrations").glob("*.json"))
      if path.is_file() and not path.is_symlink()),
    *(f"docs/example/cycle-{cycle}/{phase}.md"
      for cycle in (1, 2) for phase in ("investigation", "plan", "maker")),
)
# Include the installation root and create each parent before its children.
DIRECTORIES = sorted({parent for name in FILES for parent in Path(name).parents})


def config_path():
    return Path.home()/".config"/"smoa"/"mac.json"


def add_command(modes):
    p = modes.add_parser("install",help="Install SMoA for this user and generate the configuration")
    discovery.add_sources(p)
    p.add_argument("--from-setup", type=Path, metavar="CONFIG",
                   help="Revalidate a published profile and install only the program and CLI in vacant paths")
    p.add_argument("--confirm-reinstall", action="store_true",
                   help="Authorize installation after backup, separately from approval to archive the old CLI")


def ask_repo():
    """Inventory also works before a project has been selected."""
    cwd = discovery.repo_root(Path.cwd())
    if (cwd/".git").exists() or not sys.stdin.isatty():
        return cwd
    while True:
        print("Git project directory [Enter to choose later] > ",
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
        print("Git repository not found. Enter an existing directory or press Enter.",
              file=sys.stderr)


def locations():
    local=Path.home()/".local"
    return local/"share"/"smoa"/VERSION, local/"bin"/"smoa"


def _different_code(path):
    # Several incompatible releases used the same 0.4 directory. Compare
    # installed modules without importing them or examining user settings.
    for name in FILES:
        if not name.endswith(".py"):
            continue
        module = path / name
        if module.is_symlink() or not module.is_file():
            continue
        if not filecmp.cmp(module, SOURCE / name, shallow=False):
            return True
    return False


def other_installations():
    """Look only in SMoA's two per-user code locations, never in user profiles."""
    home = Path.home().absolute()
    roots = (
        (home / ".cache/smoa", r"launcher-source(?:-v[0-9]+)?", LAUNCHER_CACHE),
        (home / ".local/share/smoa", r"[0-9]+(?:\.[0-9]+)+", VERSION),
    )
    found = []
    for root, pattern, current in roots:
        try:
            if root.resolve() != root:
                continue
            entries = list(root.iterdir())
        except (OSError, RuntimeError):
            continue
        for path in entries:
            if not re.fullmatch(pattern, path.name):
                continue
            try:
                if path.resolve() != path or path == SOURCE or not path.is_dir():
                    continue
                if not stat.S_ISREG((path / "smoa.py").lstat().st_mode):
                    continue
                if path.name != current or _different_code(path):
                    found.append(path)
            except (OSError, RuntimeError):
                continue  # An unreadable or incomplete copy must not block setup.
    return sorted(found)


def launcher_body(dest):
    # Interpreter and path set at installation, without rereading history.
    return ("#!/bin/sh\nexec "+shlex.quote(sys.executable)+" -B "+
            shlex.quote(str(dest/"smoa.py"))+' "$@"\n').encode()


class InstallConflict(ValueError):
    """The CLI or its program directory already contains different files."""


def check_existing(dest, launcher):
    if os.path.lexists(launcher) and (
            launcher.is_symlink() or not launcher.is_file()
            or launcher.read_bytes()!=launcher_body(dest)):
        raise InstallConflict(f"{launcher} already exists with different content. No changes made.")
    if os.path.lexists(dest) and (
            any((dest/d).is_symlink() or not (dest/d).is_dir() for d in DIRECTORIES) or any(
                (dest/f).is_symlink() or not (dest/f).is_file()
                or (dest/f).read_bytes()!=(SOURCE/f).read_bytes() for f in FILES)):
        raise InstallConflict(f"{dest} already contains another installation. No changes made.")


def _require_vacant(dest, launcher):
    """A fresh install must never adopt an old tree or redirect writes through a link."""
    for path in (dest, launcher):
        for parent in reversed(path.parents):
            if parent.is_symlink():
                raise ValueError(f"Cannot reinstall through a symbolic link: {parent}")
        if os.path.lexists(path):
            raise ValueError(f"Reinstallation requires an unused path: {path}")


def install_program(dest, launcher, *, fresh=False):
    if fresh:
        _require_vacant(dest, launcher)
    dest.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    launcher.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    if fresh or not dest.exists():
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            tree = Path(tmp)/"smoa"
            for directory in DIRECTORIES:
                if fresh and (SOURCE/directory).is_symlink():
                    raise ValueError("Cannot reinstall from a linked source directory.")
                (tree/directory).mkdir(mode=0o700)
            for name in FILES:
                if fresh and not stat.S_ISREG((SOURCE/name).lstat().st_mode):
                    raise ValueError("Reinstallation requires regular source files.")
                shutil.copyfile(SOURCE/name,tree/name)
            if fresh:
                _require_vacant(dest, launcher)
            tree.rename(dest)
    if fresh or not launcher.exists():
        # Publish a complete executable without changing permissions on an existing path.
        with tempfile.TemporaryDirectory(dir=launcher.parent) as tmp:
            wrapper = Path(tmp)/"smoa"
            fd = os.open(wrapper, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
            with os.fdopen(fd, "wb") as fp:
                fp.write(launcher_body(dest))
            os.link(wrapper, launcher)


def main(args):
    if sys.version_info<(3,11):
        raise ValueError("Python 3.11 or later is required")
    dest, launcher = locations()
    if args.from_setup is not None:
        setup_tools.require_published_profile(args.from_setup)
        install_program(dest, launcher, fresh=True)
        print(f"SMoA reinstalled at {dest}. Command: {launcher}. Published profile preserved.")
        return 0
    target = config_path()
    details = target.with_name("mac.discovery.json")
    if getattr(args, "assistant_setup", False):
        discovery.choose_sources(args, target=target)
        check_existing(dest, launcher)
        install_program(dest, launcher)
        return
    check_existing(dest,launcher)
    print(f"SMoA {VERSION} · Installation for the current user",file=sys.stderr)
    print(f"Command   {launcher}\nProfile   {target}",file=sys.stderr)
    if os.path.lexists(target):
        if not target.is_file() or target.is_symlink():
            raise ValueError("Invalid configuration path. No files replaced.")
        install_program(dest,launcher)
        print("Existing profile preserved. No discovery or history reading.")
    else:
        if os.path.lexists(details):
            raise ValueError(f"{details} already exists. No files replaced.")
        if not discovery.choose_sources(args, target=target):
            if discovery.setup_scaffold.is_scaffold(target):
                install_program(dest, launcher)
            return
        if args.repo is None:
            args.repo=ask_repo()
        cfg,report=discovery.discover(args)
        install_program(dest,launcher)
        discovery.publish(target,details,cfg,report)
    available = shutil.which("smoa")
    name = "smoa" if available and Path(available).resolve()==launcher.resolve() else shlex.quote(str(launcher))
    print("SMoA installed. Help available with",name,"--help")
