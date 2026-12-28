"""Reversible backup of the stopped default Filegnos installation after consent."""
from contextlib import ExitStack
import errno
import fcntl
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile


def paths(venv: Path) -> list[Path]:
    """Keep the preview and the move list identical, including absent entries."""
    home = Path.home().absolute()
    if venv != home / ".local/share/smoa/filegnos-venv":
        raise RuntimeError("Only SMoA's managed Filegnos environment can be archived.")
    state = home / ".filegnos"
    return [*(state / ("index.sqlite" + suffix) for suffix in ("", "-wal", "-shm", "-journal")),
            state / "run/index.sock", state / "run/index.sock.dgram", venv]


def _inspect(home, path, *, directory=False):
    """Check each component from the root without traversing links."""
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(info.st_mode):
            raise RuntimeError(f"Refusing a linked Filegnos path: {part}")
        if part.is_relative_to(home):
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise RuntimeError(f"Filegnos path must be owned by you and protected from other writers: {part}")
        if part != path or directory:
            if not stat.S_ISDIR(info.st_mode):
                raise RuntimeError(f"Expected a directory: {part}")
        elif info.st_nlink != 1:
            raise RuntimeError(f"Refusing a hard-linked Filegnos path: {part}")
        elif path.name.startswith("index.sock"):
            if not stat.S_ISSOCK(info.st_mode):
                raise RuntimeError(f"Cannot verify a stale Unix socket at {part}")
        elif not stat.S_ISREG(info.st_mode):
            raise RuntimeError(f"Expected a regular Filegnos database file: {part}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _require_stale(path):
    kind = socket.SOCK_DGRAM if path.suffix == ".dgram" else socket.SOCK_STREAM
    with socket.socket(socket.AF_UNIX, kind) as client:
        client.settimeout(0.5)
        try:
            client.connect(str(path))
        except OSError as exc:
            if exc.errno == errno.ECONNREFUSED:
                return
            raise RuntimeError(f"Cannot verify that Filegnos has stopped at {path}.") from exc
    raise RuntimeError(f"Stop the active Filegnos service before backup: {path}")


def _lock_database(stack, path, identity):
    # SQLite's locking ranges include bytes beyond EOF and WAL locks in the SHM file.
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    if (info.st_dev, info.st_ino) != identity[:2]:
        raise RuntimeError(f"Filegnos state changed before backup: {path}")
    try:
        fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        raise RuntimeError(f"Stop all Filegnos readers and writers before backup: {path}") from exc


def _rollback(home, venv, snapshot, destinations, moved):
    # Never attach old WAL files to a newly created database or an active service.
    for path, identity in snapshot.items():
        if _inspect(home, path, directory=path == venv) != (None if path in moved else identity):
            return
        if path in moved and _inspect(home, destinations[path], directory=path == venv) != identity:
            return
    for path in reversed(moved):
        if _inspect(home, path, directory=path == venv) is not None:
            return
        destinations[path].rename(path)


def archive(venv: Path) -> Path:
    """Move only approved default artifacts, preserving their paths relative to home."""
    home = Path.home().absolute()
    entries = paths(venv)
    active = (Path.cwd(), Path(sys.executable).absolute(), Path(sys.prefix).absolute(), Path(__file__).absolute())
    if any(p.is_relative_to(venv) for p in active):
        raise RuntimeError("Run setup from outside the managed environment using a different Python.")
    try:
        with ExitStack() as stack:
            snapshot = {p: _inspect(home, p, directory=p == venv) for p in entries}
            sources = [p for p in entries if snapshot[p] is not None]
            if not sources:
                raise RuntimeError("No Filegnos installation or index was found to archive.")
            for path in sources:
                if path.name.startswith("index.sock"):
                    _require_stale(path)
                elif path.name in ("index.sqlite", "index.sqlite-shm"):
                    _lock_database(stack, path, snapshot[path])
            backup = Path(tempfile.mkdtemp(prefix=".smoa-filegnos-backup-", dir=home))
            destinations = {p: backup / p.relative_to(home) for p in sources}
            for target in destinations.values():
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            moved = []
            try:
                for path, target in destinations.items():
                    if _inspect(home, path, directory=path == venv) != snapshot[path]:
                        raise RuntimeError(f"Filegnos state changed during backup: {path}")
                    if path.name.startswith("index.sock"):
                        _require_stale(path)
                    if _inspect(home, target, directory=path == venv) is not None:
                        raise RuntimeError(f"Backup destination is occupied: {target}")
                    path.rename(target)
                    moved.append(path)
                if any(_inspect(home, p, directory=p == venv) is not None for p in entries):
                    raise RuntimeError("New Filegnos state appeared during backup.")
            except BaseException as exc:
                try:
                    _rollback(home, venv, snapshot, destinations, moved)
                except (OSError, RuntimeError):
                    pass  # Leave ambiguous entries in the private backup.
                raise RuntimeError(f"Filegnos backup interrupted. Check original paths and {backup}. {exc}") from exc
            return backup
    except OSError as exc:
        raise RuntimeError(f"Cannot safely archive Filegnos: {exc}") from exc
