"""Inspect and move SMoA components without importing any installed code."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import signal
import stat
import sys
import tempfile
import time

VERSION = "0.4"
SOURCE = Path(__file__).resolve().parent
FILES = (
    "credential_store.py", "credential_setup.py", "credential_probe.py", "runtime_auth.py", "service_runtime.py",
    "service_inventory.py",
    "smoa.py", "installer.py", "install_state.py", "method.py", "demo.py", "opencode_client.py", "diagnostics.py", "setup_index.py", "setup_profiles.py",
    "setup_validation.py", "setup_tools.py", "launcher_setup.py", "system_card.py", "system_card_html.py", "discovery_summary.py", "omlx_installation.py", "tools/SETUP.md",
    "engine_inventory.py", "ai_inventory.py",
    "runtime_profiles.py", "discovery.py", "local_providers.py", "model_inventory.py", "filegnos_inventory.py", "filegnos_setup.py", "filegnos_recovery.py",
    "filegnos_support/__init__.py", "filegnos_support/README.md", "filegnos_support/filegnos-0.2.0-py3-none-any.whl",
    "history_hints.py", "path_inventory.py", "supervision.py", "thermal.py", "metal.py", "calibration.py", "calibration_exchange.py", "role_selection.py",
    "model_catalog.py", "models.toml", "mac.example.json", "README.md", "LICENSE",
    "docs/MODELS.md", "docs/ROLE_GUIDE.md", "docs/ARCHITECTURE.md", "docs/CALIBRATION.md", "docs/DIAGNOSTICS.md", "docs/metal-m4-joule-per-token.csv",
    "docs/FILEGNOS.md", "docs/filegnos-benchmark.json",
    "docs/quadrants.svg", "docs/ipm.svg", "docs/ipm-overlay.svg",
    "docs/first-run.svg", "docs/after-calibration.svg",
    "docs/LANDSCAPE.md", "docs/landscape-data.json", "docs/landscape.svg",
    "docs/landscape.png", "docs/landscape.html",
    "docs/AGENT_ATLAS.md", "docs/agent-atlas.html", "docs/agent-atlas-data.json",
    "docs/agent-atlas.svg",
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
MANIFEST = ".smoa-install.json"
RECEIPT = ".smoa-backup.json"
_CORE = {"smoa.py", "installer.py", "discovery.py", "LICENSE"}
_SHA256 = re.compile(r"[a-f0-9]{64}")
VERSION_NAME = re.compile(r"[0-9]+(?:\.[0-9]+)+")


def locations():
    local = Path.home().absolute() / ".local"
    return local / "share/smoa" / VERSION, local / "bin/smoa"


def program_path(version):
    if not isinstance(version, str) or not VERSION_NAME.fullmatch(version):
        raise ValueError("Expected a numeric SMoA version, for example 0.4.")
    return locations()[0].with_name(version)


def launcher_body(dest, python=None):
    return ("#!/bin/sh\nexec " + shlex.quote(python or sys.executable) + " -B " +
            shlex.quote(str(dest / "smoa.py")) + ' "$@"\n').encode()


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def build_id(files):
    return _digest(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())


def source_files(source):
    """Fingerprint exactly what will be shipped, independently of the interpreter."""
    for directory in DIRECTORIES:
        if not stat.S_ISDIR((source / directory).lstat().st_mode):
            raise ValueError(f"Expected a direct source directory: {directory}")
    files = {}
    for name in FILES:
        path = source / name
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"Expected a regular source file: {path}")
        with path.open("rb") as stream:
            files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return files


def _write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(data, stream, sort_keys=True, indent=2)
        stream.write("\n")


def write_manifest(tree, files, wrapper):
    _write_json(tree / MANIFEST, {"schema": "smoa-install-v1", "version": VERSION,
                                 "build_id": build_id(files), "files": files,
                                 "wrapper_sha256": _digest(wrapper)})


def _check(path, *, directory=False):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(f"Refusing a symbolic link: {path}")
    if path.is_relative_to(Path.home().absolute()) and (
            info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise ValueError(f"Expected a path owned by you and protected from other writers: {path}")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Expected a directory: {path}")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a private regular file without links: {path}")
    return info


def check_parents(*paths):
    for path in paths:
        for parent in reversed(path.parents):
            try:
                _check(parent, directory=True)
            except FileNotFoundError:
                break


@contextmanager
def _open(path):
    info = _check(path)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not os.path.samestat(info, os.fstat(fd)):
            raise ValueError(f"File changed while reading: {path}")
        yield stream


def _read(path):
    # Metadata and generated shell wrappers are small, even for long paths.
    with _open(path) as stream:
        data = stream.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError(f"Oversized SMoA metadata or wrapper: {path}")
        return data


def _json(path, raw):
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid SMoA metadata: {path}")
    return data


def _wrapper(path):
    """Recognize the exact generated wrapper, including an older Python path."""
    body = _read(path)
    try:
        args = shlex.split(body.decode()) if body.startswith(b"#!/bin/sh\nexec ") else []
    except ValueError:
        args = []
    if len(args) != 6 or not Path(args[2]).is_absolute():
        raise ValueError(f"Unrecognized command at {path}.")
    version = Path(args[4]).parent.name
    if not VERSION_NAME.fullmatch(version) or body != launcher_body(program_path(version), args[2]):
        raise ValueError(f"Unrecognized command at {path}.")
    return _digest(body), Path(args[2]), version


def _tree(root, allowed):
    """Inspect only known paths, rejecting extra files and even empty foreign directories."""
    directories = {p.as_posix() for name in allowed for p in Path(name).parents}
    files = {}

    def visit(folder):
        _check(folder, directory=True)
        for path in folder.iterdir():
            name = path.relative_to(root).as_posix()
            if name in directories:
                visit(path)
            elif name in allowed:
                with _open(path) as stream:
                    files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
            else:
                raise ValueError(f"Untracked path in SMoA installation: {path}")

    visit(root)
    return files


@dataclass(frozen=True)
class Installation:
    status: str
    reason: str = ""
    files: dict | None = None
    wrapper: str | None = None
    version: str = VERSION

    @property
    def can_archive(self):
        return self.files is not None


def _inspect(dest, launcher, source, command):
    version = dest.name
    wrapper, python = command[:2] if command and command[2] == version else (None, None)
    if not os.path.lexists(dest):
        if wrapper:
            return Installation("damaged", f"Only the generated SMoA command remains for {dest}.",
                                {}, wrapper, version)
        return Installation("absent", version=version)
    _check(dest, directory=True)
    metadata = dest / MANIFEST
    if not os.path.lexists(metadata):
        # Pre-manifest 0.4 releases used the same wrapper and file layout.
        files = _tree(dest, set(FILES) | {"quadranti.svg", "setup_prompt.py", "setup_scaffold.py",
                                         "executable_inventory.py"})
        if (not _CORE <= files.keys() or b"launcher_body" not in _read(dest / "installer.py")
                or b"SMoA" not in _read(dest / "smoa.py")):
            raise ValueError(f"Cannot identify the installation at {dest}.")
        return Installation("legacy", f"SMoA {version} predates the installation manifest.", files, wrapper, version)

    raw = _read(metadata)
    data = _json(metadata, raw)
    expected = data.get("files")
    if (data.get("schema") != "smoa-install-v1" or data.get("version") != version
            or not isinstance(expected, dict) or not _CORE <= expected.keys()
            or MANIFEST in expected or data.get("build_id") != build_id(expected)
            or any(name in ("", ".") or Path(name).is_absolute() or ".." in Path(name).parts
                   or Path(name).as_posix() != name or not isinstance(value, str) or not _SHA256.fullmatch(value)
                   for name, value in expected.items())
            or not isinstance(data.get("wrapper_sha256"), str) or not _SHA256.fullmatch(data["wrapper_sha256"])):
        raise ValueError(f"Invalid installation manifest at {metadata}.")
    if wrapper and wrapper != data["wrapper_sha256"]:
        raise ValueError(f"The command at {launcher} does not match the installation manifest.")
    files = _tree(dest, expected.keys() | {MANIFEST})
    fingerprint = _digest(raw)
    if files.get(MANIFEST) != fingerprint:
        raise ValueError(f"Manifest changed during inspection: {metadata}")
    if files != {**expected, MANIFEST: fingerprint} or not wrapper or not launcher.stat().st_mode & 0o100:
        return Installation("damaged", f"SMoA {version} has missing or locally changed files.", files, wrapper, version)
    if version != VERSION:
        return Installation("legacy", f"The command uses SMoA {version}.", files, wrapper, version)
    if source is not None and (not python.is_file() or not os.access(python, os.X_OK)):
        return Installation("update", "The installed command's Python is unavailable.", files, wrapper)
    if source is not None and source != dest and expected != source_files(source):
        return Installation("update", f"A different SMoA {VERSION} build is available.", files, wrapper)
    return Installation("current", files=files, wrapper=wrapper)


def inspect(source=None, *, version=None):
    try:
        dest, launcher = locations()
        check_parents(dest, launcher)
        command = _wrapper(launcher) if os.path.lexists(launcher) else None
        if version is None:
            version = command[2] if command else VERSION
        return _inspect(program_path(version), launcher, source, command)
    except (OSError, ValueError, RecursionError) as exc:
        return Installation("unknown", str(exc))


def _protect_active(dest):
    for path in (SOURCE, Path.cwd(), Path(sys.executable).absolute(), Path(sys.prefix).absolute()):
        if path.is_relative_to(dest):
            raise ValueError(f"Run from a separate checkout and interpreter outside {dest}.")


@contextmanager
def locked():
    """Serialize SMoA writers without leaving a lock file or locking Filegnos."""
    dest, launcher = locations()
    check_parents(dest, launcher)
    # A launcher cache or an orphaned wrapper can exist before the first install.
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    check_parents(dest, launcher)
    fd = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another SMoA installation operation is already in progress.") from exc
        # A terminal interrupt between the two renames must not split the CLI.
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    finally:
        os.close(fd)


def _backups():
    return locations()[0].parent / "backups"


def _check_backup_root():
    root = _backups()
    check_parents(root)
    if os.path.lexists(root):
        _check(root, directory=True)
    return root


def _move(source, target):
    if os.path.lexists(target):
        raise ValueError(f"Destination is occupied: {target}")
    if stat.S_ISDIR(source.lstat().st_mode):
        source.rename(target)
    else:
        # link() never replaces a concurrently created command.
        os.link(source, target, follow_symlinks=False)
        try:
            source.unlink()
        except BaseException:
            if os.path.samestat(source.lstat(), target.lstat()):
                target.unlink()
            raise


def move_pair(moves):
    """Undo a partial move if the original paths are still free."""
    moved = []
    try:
        for source, target in moves:
            info = source.lstat()
            _move(source, target)
            moved.append((source, target, info))
    except BaseException as exc:
        for source, target, info in reversed(moved):
            if not os.path.samestat(info, target.lstat()) or os.path.lexists(source):
                raise ValueError(f"Move interrupted. Check {source} and {target} before retrying.") from exc
            _move(target, source)
        raise


def archive_group(record, paths):
    """Publish a complete backup with one rename, reversing moves on failure."""
    root = _check_backup_root()
    root.mkdir(mode=0o700, exist_ok=True)
    _check(root, directory=True)
    stage = Path(tempfile.mkdtemp(prefix=f".smoa-{time.time_ns()}-", dir=root))
    backup = stage.with_name(stage.name[1:])
    receipt = stage / RECEIPT
    try:
        _write_json(receipt, record)
        moves = [(path, stage / name) for path, name in paths]
        move_pair([*moves, (stage, backup)])
    except BaseException as exc:
        # Never recursively remove a staging area. A failed rollback can leave
        # the user's only copy inside it.
        if all(entry == receipt for entry in stage.iterdir()):
            receipt.unlink(missing_ok=True)
            stage.rmdir()
            raise ValueError(f"Archive interrupted. Original paths retained. {exc}") from exc
        raise ValueError(f"Archive interrupted. Check original paths and {stage}. {exc}") from exc
    return backup


def archive(state, *, kind="uninstall"):
    """Caller holds locked(). Recheck what was previewed before moving either path."""
    dest = program_path(state.version)
    launcher = locations()[1]
    _protect_active(dest)
    if not state.can_archive:
        raise ValueError("No verified SMoA installation to archive.")
    current = inspect(version=state.version)
    if not current.can_archive or (current.files, current.wrapper) != (state.files, state.wrapper):
        raise ValueError("SMoA installation changed after inspection. Please retry.")
    paths = []
    if state.files:
        paths.append((dest, state.version))
    if state.wrapper:
        paths.append((launcher, launcher.name))
    return archive_group({"schema": "smoa-backup-v1", "kind": kind, "version": state.version,
                          "files": state.files, "wrapper": state.wrapper}, paths)


def backup_path(selected=None, *, cli_only=False):
    root = _check_backup_root()
    if not os.path.lexists(root):
        raise ValueError("No SMoA backup is available.")
    if selected is None:
        for path in sorted(root.glob("smoa-*"), reverse=True):
            _check(path, directory=True)
            names = {p.name for p in path.iterdir()}
            if names.intersection({VERSION, "smoa"}):
                return path
            if not cli_only and ("cache" in names or any(map(VERSION_NAME.fullmatch, names))):
                return path
        raise ValueError("No SMoA backup is available.")
    path = Path(selected).expanduser().absolute()
    if path.parent != root or not path.name.startswith("smoa-"):
        raise ValueError(f"Select an SMoA backup directly under {root}.")
    _check(path, directory=True)
    return path


def backup_record(backup):
    check_parents(backup)
    _check(backup, directory=True)
    receipt = backup / RECEIPT
    return _json(receipt, _read(receipt))


def restore_plan(backup):
    record = backup_record(backup)
    # Backups made before version selection always refer to 0.4.
    version = record.get("version", "0.4")
    dest = program_path(version)
    launcher = locations()[1]
    check_parents(dest, launcher)
    if os.path.lexists(dest) or (record.get("wrapper") and os.path.lexists(launcher)):
        raise ValueError("Restore requires vacant SMoA destination paths.")
    _protect_active(backup / version)
    saved = backup / launcher.name
    command = _wrapper(saved) if os.path.lexists(saved) else None
    state = _inspect(backup / version, saved, None, command)
    if (record.get("schema") != "smoa-backup-v1" or record.get("kind") not in ("update", "uninstall")
            or "wrapper" not in record
            or (command and command[2] != version) or not state.can_archive
            or state.files != record.get("files") or state.wrapper != record.get("wrapper")):
        raise ValueError(f"Backup is incomplete or changed: {backup}")
    moves = []
    if state.files:
        moves.append((backup / version, dest))
    if state.wrapper:
        moves.append((saved, launcher))
    return record, moves


def restore(backup, preview=None):
    """Caller holds locked(). Check the entire backup again before moving it."""
    plan = restore_plan(backup)
    if preview is not None and plan != preview:
        raise ValueError("Backup changed after preview.")
    if plan[0]["wrapper"]:
        locations()[1].parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    move_pair(plan[1])


def pending_reinstall():
    """Unrelated cache and version backups never trigger or mask a CLI offer."""
    try:
        check_parents(*locations())
        if any(os.path.lexists(path) for path in locations()):
            return False
        record, _ = restore_plan(backup_path(cli_only=True))
        return record["kind"] == "uninstall"
    except (OSError, ValueError, RecursionError):
        return False
