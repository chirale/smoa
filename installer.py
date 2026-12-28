"""Local per-user installation without changing the shell or services."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

import discovery
import install_state
from install_state import (DIRECTORIES, FILES, SOURCE, VERSION, launcher_body,
                           locations, pending_reinstall)
import setup_tools

LAUNCHER_CACHE = "launcher-source-v13"


def config_path():
    return Path.home()/".config"/"smoa"/"mac.json"


def add_command(modes):
    p = modes.add_parser("install",help="Install or update the per-user CLI and preserve existing settings")
    discovery.add_sources(p)
    p.add_argument("--from-setup", type=Path, metavar="CONFIG",
                   help="Revalidate a published profile and install only the program and CLI in vacant paths")
    p.add_argument("--confirm-reinstall", action="store_true",
                   help="Authorize a fresh CLI installation from a validated setup")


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


class InstallConflict(ValueError):
    """The installed pair cannot safely be updated."""


def inspect_installation():
    return install_state.inspect(SOURCE)


def uninstall_command():
    script = SOURCE / "uninstall.sh"
    if script.is_file() and not script.is_symlink() and not SOURCE.is_relative_to(locations()[0]):
        return shlex.join(["sh", str(script)])
    return None


def check_existing(dest, launcher):
    if (dest, launcher) != locations():
        raise ValueError("Expected the per-user SMoA installation paths.")
    state = inspect_installation()
    if state.status not in {"absent", "current", "update"}:
        command = uninstall_command() if state.can_archive else None
        hint = f" Preview a reversible uninstall with {command} --dry-run" if command else ""
        raise InstallConflict(f"{state.reason} No files replaced.{hint}")
    return state


def _stage(tree, wrapper, dest):
    files = install_state.source_files(SOURCE)
    for directory in DIRECTORIES:
        (tree / directory).mkdir(mode=0o700)
    for name in FILES:
        shutil.copyfile(SOURCE / name, tree / name)
    if install_state.source_files(tree) != files:
        raise ValueError("The SMoA source changed during installation.")
    body = launcher_body(dest)
    with wrapper.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o700)
        stream.write(body)
    install_state.write_manifest(tree, files, body)


def install_program(dest, launcher, *, fresh=False):
    """Stage both artifacts first. Only an intact managed build may be upgraded."""
    state = check_existing(dest, launcher)
    if fresh and state.status != "absent":
        raise ValueError("Reinstallation requires unused program and command paths.")
    if state.status == "current":
        return
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    launcher.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with install_state.locked(), tempfile.TemporaryDirectory(dir=dest.parent) as tmp, \
            tempfile.TemporaryDirectory(dir=launcher.parent) as bin_tmp:
        tree, wrapper = Path(tmp) / VERSION, Path(bin_tmp) / "smoa"
        _stage(tree, wrapper, dest)
        if check_existing(dest, launcher) != state:
            raise InstallConflict("SMoA installation changed while staging. Please retry.")
        backup = install_state.archive(state, kind="update") if state.status == "update" else None
        try:
            install_state.move_pair([(tree, dest), (wrapper, launcher)])
        except BaseException as exc:
            if backup is not None:
                try:
                    install_state.restore(backup)
                except (OSError, ValueError) as error:
                    raise InstallConflict(f"Update interrupted. Check {backup} and the active paths: {error}") from exc
            raise
        if backup is not None:
            print(f"Previous SMoA build saved at {backup}", file=sys.stderr)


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
    check_existing(dest, launcher)
    if getattr(args, "assistant_setup", False):
        discovery.choose_sources(args, target=target)
        install_program(dest, launcher)
        return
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
