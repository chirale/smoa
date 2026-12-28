"""Reconcile approved AI directories with the Filegnos service's checkpoint."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import sys
import unicodedata

import engine_inventory
from filegnos_inventory import Filegnos
import filegnos_setup
import model_inventory


def _known(home):
    """Look up literal names only. Filegnos owns all recursive enumeration."""
    yield from model_inventory.default_roots(home)
    for name in ("AI", "DS4", "ds4", ".ollama/models"):
        yield home / name
    store = os.environ.get("OLLAMA_MODELS")
    if store and Path(store).is_absolute():
        yield Path(store)
    folders = [Path(p) for p in os.get_exec_path() if Path(p).is_absolute()]
    folders.extend(home / name for name in (
        ".local/bin", ".opencode/bin", ".omlx/bin", ".unsloth/studio/venv/bin",
        ".unsloth/studio/.venv/bin", "Applications/oMLX.app/Contents/MacOS"))
    folders.extend((Path("/usr/local/bin"), Path("/opt/homebrew/bin"),
                    Path("/Applications/oMLX.app/Contents/MacOS")))
    for folder in dict.fromkeys(folders):
        for name in engine_inventory.PROGRAM_NAMES:
            if name == "splash":
                continue
            command = folder / name
            try:
                if command.is_file():
                    target = command.resolve(strict=True)
                    if target.name.lower() in engine_inventory.PROGRAM_NAMES:
                        yield target.parent
            except (OSError, RuntimeError):
                continue


def _directory(path, home):
    """Do not implicitly follow a link, index a home or absorb an entire volume."""
    try:
        if (str(path).isprintable() and path.is_dir() and path.resolve(strict=True) == path
                and not home.is_relative_to(path) and not path.is_mount()
                and path.parent not in (Path("/"), Path("/Volumes"), Path("/Users"), Path("/home"))
                and ".filegnos" not in path.parts):
            return path.stat()
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _case_alias(path, boundary):
    """Filegnos v1 compares checkpoint and exclusion prefixes literally."""
    depth = min(len(path.parts), len(boundary.parts))
    left, right = Path(*path.parts[:depth]), Path(*boundary.parts[:depth])
    if left == right or (unicodedata.normalize("NFC", str(left)).casefold() !=
                         unicodedata.normalize("NFC", str(right)).casefold()):
        return False
    try:
        return left.samefile(right)
    except OSError:
        # An inaccessible spelling cannot establish a separate directory.
        return True


def _exclusions(roots):
    for row in roots.values():
        for key in ("paths", "mount_paths"):
            yield from map(Path, row["exclusions"][key])


def _check_exclusion_names(path, roots):
    # A case-only rename below an approved root also evades a literal
    # exclusion. Check only its ancestors, never enter the excluded directory.
    for blocked in _exclusions(roots):
        if not blocked.is_relative_to(path):
            continue
        parent = path
        for name in blocked.relative_to(path).parts:
            child = parent / name
            if not os.path.lexists(child):
                break
            with os.scandir(parent) as entries:
                if not any(entry.name == name for entry in entries):
                    raise ValueError("Filegnos exclusion spelling changed. Review the saved exclusions.")
            if child.is_symlink() or not child.is_dir():
                break
            parent = child


def _plan(client, roots, extra):
    home = Path.home().resolve()
    proposed = [Path(p).expanduser().absolute() for p in extra] if extra else _known(home)
    selected = {}
    seen = set()
    boundaries = [*map(Path, roots), *_exclusions(roots)]
    for path in sorted(set(proposed)):
        info = _directory(path, home)
        if info is None:
            if extra:
                raise ValueError(f"--scan requires a direct, specific AI directory: {str(path)!r}")
            continue
        identity = info.st_dev, info.st_ino
        if identity in seen or any(parent in selected for parent in path.parents):
            continue
        if any(_case_alias(path, boundary) for boundary in boundaries):
            message = (f"Cannot scan {path} with an alternate spelling of a Filegnos root "
                       "or exclusion. Use the spelling saved in Filegnos.")
            if extra:
                raise ValueError(message)
            print(message, file=sys.stderr)
            continue
        seen.add(identity)
        owner = next((row for root, row in roots.items() if path.is_relative_to(root)), None)
        if owner is not None:
            policy = owner["exclusions"]
            excluded = any(path.is_relative_to(p) for p in (*policy["paths"], *policy["mount_paths"]))
            node = None if excluded else client._call("get", path=str(path))
            # Filegnos can widen a refresh to an ancestor for a new subtree,
            # or to the whole owning root after a mount policy change.
            if excluded or (str(path) != owner["path"] and
                            (not node or node["kind"] != "directory" or policy.get("mount_types"))):
                message = (f"Cannot scan {path} within the saved exclusions and scope. "
                           "Review the owning Filegnos checkpoint before refreshing it.")
                if extra:
                    raise ValueError(message)
                print(message, file=sys.stderr)
                continue
            if (not extra and node and node["coverage_complete"] and
                    (node["dev"], node["ino"], node["mtime_ns"], node["ctime_ns"]) ==
                    (str(info.st_dev), str(info.st_ino), info.st_mtime_ns, info.st_ctime_ns)):
                continue
        selected[path] = identity
    return selected


def _approve(paths, database):
    print("Filegnos can index or refresh these directories recursively (metadata only):",
          file=sys.stderr)
    for path in paths:
        print(f"  {path}", file=sys.stderr)
    print(f"Use this service database: {filegnos_setup._display(database)}",
          "For a custom database, decline and rerun with --filegnos-db PATH.",
          "Index the listed directories? [y/N] > ", sep="\n", end="", flush=True, file=sys.stderr)
    try:
        return input().strip().casefold() in {"y", "yes", "s", "si", "sì"}
    except (EOFError, KeyboardInterrupt, OSError):
        print(file=sys.stderr)
        return False


def _verify_database(index, roots):
    # API v1 omits the database path. Compare the exact checkpoint stamps,
    # including the scan times, before writing and before reporting success.
    stamps = {row[0]: (row[1], row[2]) for row in index.db.execute(
        "SELECT path, generation, scanned_ns FROM roots")}
    if stamps != {path: (r["generation"], r["scanned_ns"]) for path, r in roots.items()}:
        raise RuntimeError("The Filegnos database and service checkpoints differ. "
                           "Check --filegnos-db PATH and retry when the index is stable.")


def update(extra=(), *, database=None, interactive=True, started=False) -> list[Path]:
    """Explicit --scan replaces suggestions. Never add scans from piped input."""
    terminal = interactive and sys.stdin is not None and sys.stdin.isatty()
    if not extra and not terminal:
        return []
    client = Filegnos()
    roots = client._checkpoints()
    paths = _plan(client, roots, extra)
    if not paths:
        return []
    default = Path.home() / ".filegnos/index.sqlite"
    db = Path(database).expanduser().absolute() if database is not None else default
    if started and db != default:
        raise ValueError("The newly started Filegnos service uses the default database.")
    # Two empty databases have identical status. For a reused empty service
    # require the operator to identify the database even with explicit paths.
    if not extra or (not roots and not started and database is None):
        if not terminal:
            raise ValueError("For an existing empty Filegnos service, specify its database with "
                             '--filegnos-db PATH (default: --filegnos-db "$HOME/.filegnos/index.sqlite").')
        if not _approve(paths, db):
            print("Reusing the existing Filegnos index without scanning.", file=sys.stderr)
            return []
    try:
        from filegnos import Index
        from filegnos.semantic import VERSION

        # A writer can create or migrate a database. Open only an existing,
        # compatible, private checkpoint with the same extractor as this client.
        with Index(db, read_only=True) as reader:
            schema = reader.db.execute("PRAGMA user_version").fetchone()[0]
            row = reader.db.execute("SELECT value FROM settings WHERE key='extractor_version'").fetchone()
            if (schema != filegnos_setup._INDEX_SCHEMA or not row
                    or row[0] != str(VERSION) or row[0] != filegnos_setup._EXTRACTOR_VERSION):
                raise RuntimeError("Incompatible Filegnos index or extractor. No directories scanned.")
            _verify_database(reader, roots)
        with Index(db) as writer:
            for path, identity in paths.items():
                info = _directory(path, Path.home().resolve())
                if info is None or identity != (info.st_dev, info.st_ino):
                    raise ValueError(f"Directory changed before indexing: {path}")
                _check_exclusion_names(path, roots)
                print(f"Indexing {path}", file=sys.stderr, flush=True)
                result = writer.scan(path)
                if result["errors"]:
                    print(f"Partial Filegnos coverage for {path}. Check directory permissions.",
                          file=sys.stderr)
            _verify_database(writer, client._checkpoints())
    except (ImportError, OSError, sqlite3.Error) as exc:
        raise RuntimeError("Cannot update the Filegnos index. Check --filegnos-db PATH, "
                           "client version and database permissions.") from exc
    return list(paths)
