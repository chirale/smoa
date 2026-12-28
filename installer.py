"""Local per-user installation without changing the shell or services."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile

import install_state
from install_state import (DIRECTORIES, FILES, SOURCE, VERSION, launcher_body,
                           locations, pending_reinstall)
import setup_tools

LAUNCHER_CACHE = "launcher-source-v19"


def config_path():
    return Path.home()/".config"/"smoa"/"mac.json"


def add_setup_options(setup):
    setup.add_argument("--out", type=Path, default=config_path(), help="Configuration destination")
    setup.add_argument("--repo", type=Path, default=Path.cwd(), help="Git project for the profile")
    profiles = setup.add_mutually_exclusive_group()
    profiles.add_argument("--inventory-only", action="store_true", help="Skip profile setup even on Apple Silicon")
    profiles.add_argument("--replace-draft", action="store_true",
                          help="Back up and rebuild a recognized incomplete draft without asking for confirmation")
    scope = setup.add_mutually_exclusive_group()
    scope.add_argument("--scan", type=Path, action="append", default=[], metavar="DIR",
                       help="Authorize a Filegnos metadata scan of this directory only (repeatable)")
    scope.add_argument("--no-scan", action="store_true", help="Use the current index without proposing scans")
    setup.add_argument("--filegnos-db", type=Path, help="Existing database used by the running service")
    setup.add_argument("--check", action="append", default=[], help="Project check to save without running it")
    setup.add_argument("--select", action="append", default=[], metavar="PROFILE=PATH", help="Explicit model selection")
    setup.add_argument("--route", action="append", default=[], metavar="PROFILE=PROVIDER/MODEL", help="Explicit OpenCode route")
    setup.add_argument("--bin", action="append", default=[], metavar="SERVICE=PATH", help="Explicit executable")
    setup.add_argument("--opencode-config", action="append", type=Path, default=[], help="Local OpenCode JSON or JSONC")


def add_command(modes):
    p = modes.add_parser("install",help="Install or update the per-user CLI and preserve existing settings")
    add_setup_options(p)
    # Older scripts may explicitly request the current safe defaults.
    p.add_argument("--no-history", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--no-home-search", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(install_cli=True, prepared_service="reused")
    p.add_argument("--from-setup", type=Path, metavar="CONFIG",
                   help="Revalidate a published profile and install only the program and CLI in vacant paths")
    p.add_argument("--confirm-reinstall", action="store_true",
                   help="Authorize a fresh CLI installation from a validated setup")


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
    install_program(dest, launcher)
    return 0
