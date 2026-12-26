"""Bounded PATH metadata inventory, without executing or reading command bodies."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import stat
import unicodedata


def command_names(names):
    """Validate literal command basenames before any filesystem inspection."""
    if isinstance(names, str):
        names = (names,)
    values = list(names)
    if any(not isinstance(name, str) or not name or name in {".", ".."}
           or "/" in name or "\\" in name
           or any(unicodedata.category(char).startswith("C") for char in name)
           for name in values):
        raise ValueError("--command requires a command name without path separators or control characters")
    return tuple(sorted(set(values)))


def _absolute(path, cwd):
    # PATH entries are literal: do not expand ~, variables, quotes or symlink/..
    # components before inspecting them with the same traversal as the shell.
    path = Path(path)
    return path if path.is_absolute() else cwd / path


def _under_home(path, home):
    return path.is_relative_to(home)


def _record(path, directory, index, home, *, requested=False):
    try:
        info = path.lstat()
    except OSError:
        return None
    linked = stat.S_ISLNK(info.st_mode)
    if not linked and not stat.S_ISREG(info.st_mode):
        return None
    row = {"name": path.name, "path": str(path), "directory": str(directory),
           "path_index": index, "kind": "symlink" if linked else "file",
           "under_home": _under_home(path, home), "requested": requested,
           "executable": False, "effective": False, "shadowed_by": None}
    if linked:
        try:
            row["link_target"] = os.readlink(path)
        except OSError:
            row["status"] = "unreadable"
            return row
    try:
        row["resolved_target"] = str(path.resolve(strict=False))
        target = path.stat() if linked else info
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) or getattr(exc, "errno", None) == errno.ELOOP:
            row["status"] = "link_loop"
        elif isinstance(exc, FileNotFoundError):
            row["status"] = "missing_target"
        else:
            row["status"] = "unreadable"
        return row if linked or requested else None
    if not stat.S_ISREG(target.st_mode):
        row["status"] = "not_regular"
    else:
        row["executable"] = os.access(path, os.X_OK)
        row["status"] = "available" if row["executable"] else "not_executable"
    # A requested non-executable file is useful evidence. Ordinary data files
    # in a PATH directory do not belong in the general command inventory.
    return row if linked or requested or row["executable"] else None


def scan(home, names=(), *, path_entries=None, max_entries=20_000, max_commands=2_000):
    """Inspect inherited PATH order; named lookups bypass enumeration limits.

    `available` and `effective` refer to filesystem metadata and PATH precedence,
    not working interpreters, engine compatibility or successful execution.
    Returned rows have stable PATH/name order. A truncated enumeration is partial;
    explicit names are checked in every PATH directory even then.
    """
    names = command_names(names)
    if any(type(value) is not int or value < 0 for value in (max_entries, max_commands)):
        raise ValueError("PATH inventory limits must be nonnegative integers")
    cwd = Path.cwd()
    home = _absolute(home, cwd)
    path_present = path_entries is not None or "PATH" in os.environ
    entries = (list(path_entries) if path_entries is not None else
               os.environ.get("PATH", "").split(os.pathsep) if path_present else [])
    result = {"commands": [], "directories": [], "requested_names": list(names),
              "unavailable_requested": [], "entries_examined": 0, "named_lookups": 0,
              "truncated": False, "path_present": path_present,
              "path_source": "provided" if path_entries is not None else "environment",
              "runtime_verified": False}
    rows = {}
    seen_directories = {}
    enumeration_stopped = False
    ordinary_count = 0
    for index, entry in enumerate(entries):
        directory = _absolute(entry or ".", cwd)
        folder = {"path": str(directory), "path_index": index,
                  "under_home": _under_home(directory, home), "enumerated": False}
        result["directories"].append(folder)
        # These exact probes always run, including for directories reached after
        # a broad enumeration exhausted its entry or command budget.
        for name in names:
            result["named_lookups"] += 1
            row = _record(directory / name, directory, index, home, requested=True)
            if row is not None:
                rows[index, name] = row
        try:
            directory_info = directory.stat()
            if not stat.S_ISDIR(directory_info.st_mode):
                folder["status"] = "not_directory"
                continue
        except FileNotFoundError:
            folder["status"] = "missing"
            continue
        except OSError:
            folder["status"] = "unreadable"
            continue
        folder["status"] = "available"
        identity = (directory_info.st_dev, directory_info.st_ino)
        if identity in seen_directories:
            folder.update(status="duplicate", duplicate_of=seen_directories[identity])
            continue
        seen_directories[identity] = index
        if enumeration_stopped or result["entries_examined"] >= max_entries or ordinary_count >= max_commands:
            result["truncated"] = True
            enumeration_stopped = True
            continue
        try:
            with os.scandir(directory) as children:
                for child in children:
                    if result["entries_examined"] >= max_entries or ordinary_count >= max_commands:
                        result["truncated"] = True
                        enumeration_stopped = True
                        break
                    result["entries_examined"] += 1
                    if (index, child.name) in rows:
                        continue
                    row = _record(directory / child.name, directory, index, home,
                                  requested=child.name in names)
                    if row is not None:
                        rows[index, child.name] = row
                        ordinary_count += 1
                else:
                    folder["enumerated"] = True
        except OSError:
            folder["status"] = "unreadable"
    first = {}
    for key in sorted(rows):
        row = rows[key]
        previous = first.get(row["name"])
        row["shadowed_by"] = previous
        if row["executable"] and previous is None:
            row["effective"] = True
            first[row["name"]] = row["path"]
        result["commands"].append(row)
    result["unavailable_requested"] = [name for name in names if name not in first]
    result["command_count"] = len(result["commands"])
    return result
