"""Bounded metadata-only inventory of local DwarfStar executable candidates."""
from __future__ import annotations

from collections import deque
from itertools import islice
import os
from pathlib import Path
import stat


# These trees are unrelated to a normal user-installed inference checkout and
# can be enormous. Hidden directories are also excluded at every level.
_SKIP_DIRS = {
    "Library", "System", "Applications", "Caches", "Cache", "cache", "caches",
    "node_modules", "__pycache__", "site-packages", "venv", "env",
}
_NON_EXECUTABLE_SUFFIXES = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx",
    ".o", ".obj", ".a", ".so", ".dylib", ".dll", ".lib",
    ".md", ".rst", ".txt", ".log", ".json", ".jsonc", ".toml",
    ".yaml", ".yml", ".xml", ".html", ".css", ".map",
    ".gguf", ".safetensors", ".pt", ".pth", ".onnx",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".zst", ".7z",
    ".png", ".jpg", ".jpeg", ".svg", ".pdf",
}


def _candidate(path: Path, boundary: Path) -> bool:
    if not path.name.startswith("ds4") or path.suffix.lower() in _NON_EXECUTABLE_SUFFIXES:
        return False
    try:
        target = path.resolve(strict=True)
        return (target.is_relative_to(boundary)
                and target.suffix.lower() not in _NON_EXECUTABLE_SUFFIXES
                and stat.S_ISREG(target.stat().st_mode)
                and os.access(path, os.X_OK))
    except (OSError, RuntimeError):
        return False


def scan_dwarfstar(home, *, max_depth=6, max_entries=50_000) -> dict:
    """Find ds4* executable candidates without running or reading their contents.

    Home has depth zero. Directory symlinks are never traversed; file symlinks
    must resolve inside home. Candidates are evidence for discovery, not proof
    that a file implements a server. Entry/depth limits or inaccessible folders
    set ``truncated`` so a caller cannot mistake a partial search for uniqueness.

    A directory larger than the remaining entry budget is not partially used:
    its arbitrary filesystem order must not decide which candidate is found.
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth must be a nonnegative integer")
    if type(max_entries) is not int or max_entries < 1:
        raise ValueError("max_entries must be a positive integer")
    result = {"candidates": [], "truncated": False}
    try:
        root = Path(home).expanduser().absolute()
        if root.is_symlink() or not root.is_dir():
            result["truncated"] = True
            return result
        boundary = root.resolve(strict=True)
    except (OSError, RuntimeError):
        result["truncated"] = True
        return result

    pending = deque([(root, 0)])
    found = set()
    remaining = max_entries
    while pending:
        folder, depth = pending.popleft()
        if remaining == 0:
            result["truncated"] = True
            break
        try:
            with os.scandir(folder) as stream:
                entries = list(islice(stream, remaining + 1))
            if len(entries) > remaining:
                result["truncated"] = True
                break
            remaining -= len(entries)
            entries.sort(key=lambda entry: entry.name)
        except OSError:
            result["truncated"] = True
            continue
        for entry in entries:
            path = folder / entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                        continue
                    if depth == max_depth:
                        result["truncated"] = True
                    else:
                        pending.append((path, depth + 1))
                elif _candidate(path, boundary):
                    found.add(str(path))
            except OSError:
                result["truncated"] = True
    result["candidates"] = sorted(found)
    return result
