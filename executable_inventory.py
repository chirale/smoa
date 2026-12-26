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


def _candidate_state(path: Path, boundary: Path):
    if not path.name.startswith("ds4") or path.suffix.lower() in _NON_EXECUTABLE_SUFFIXES:
        return None
    try:
        target = path.resolve(strict=True)
        if (target.is_relative_to(boundary)
                and target.suffix.lower() not in _NON_EXECUTABLE_SUFFIXES
                and stat.S_ISREG(target.stat().st_mode)):
            return "executable" if os.access(path, os.X_OK) else "not_executable"
    except (OSError, RuntimeError):
        pass
    return None


def scan_dwarfstar(home, *, max_depth=6, max_entries=50_000,
                   detailed=False, allow_root_symlink=False) -> dict:
    """Find ds4* executable candidates without running or reading their contents.

    The root has depth zero. An explicitly supplied root alias may be resolved;
    interior directory symlinks are never traversed, and file symlinks must stay
    inside the resolved root. Candidates are evidence for discovery, not proof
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
    details = {"roots": [], "truncation_reasons": [], "truncation_details": [],
               "truncation_details_omitted": 0, "not_executable": [], "not_executable_omitted": 0,
               "counts": {"entries_seen": 0, "directories_scanned": 0, "candidates": 0, "not_executable": 0},
               "limits": {"max_depth": max_depth, "max_entries": max_entries}}

    def truncate(reason, path):
        result["truncated"] = True
        if reason not in details["truncation_reasons"]:
            details["truncation_reasons"].append(reason)
        if len(details["truncation_details"]) < 20:
            details["truncation_details"].append({"reason": reason, "path": str(path)})
        else:
            details["truncation_details_omitted"] += 1

    def finish():
        details["counts"]["candidates"] = len(result["candidates"])
        return {**result, **details} if detailed else result

    try:
        root = Path(home).expanduser().absolute()
        root_info = {"path": str(root), "resolved_path": None}
        details["roots"].append(root_info)
        if root.is_symlink() and not allow_root_symlink:
            truncate("root_symlink", root)
            return finish()
        if not root.is_dir():
            truncate("root_unavailable", root)
            return finish()
        boundary = root.resolve(strict=True)
        root_info["resolved_path"] = str(boundary)
        if boundary.parent == boundary:
            truncate("filesystem_root", root)
            return finish()
        if allow_root_symlink:
            root = boundary
    except (OSError, RuntimeError):
        truncate("root_unavailable", home)
        return finish()

    pending = deque([(root, 0)])
    found = set()
    remaining = max_entries
    while pending:
        folder, depth = pending.popleft()
        if remaining == 0:
            truncate("entry_limit", folder)
            break
        try:
            with os.scandir(folder) as stream:
                entries = list(islice(stream, remaining + 1))
            details["counts"]["directories_scanned"] += 1
            details["counts"]["entries_seen"] += len(entries)
            if len(entries) > remaining:
                truncate("entry_limit", folder)
                break
            remaining -= len(entries)
            entries.sort(key=lambda entry: entry.name)
        except OSError:
            truncate("directory_unreadable", folder)
            continue
        for entry in entries:
            path = folder / entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith(".") or entry.name in _SKIP_DIRS:
                        continue
                    if depth == max_depth:
                        truncate("depth_limit", path)
                    else:
                        pending.append((path, depth + 1))
                else:
                    state = _candidate_state(path, boundary)
                    if state == "executable":
                        found.add(str(path))
                    elif state == "not_executable":
                        details["counts"]["not_executable"] += 1
                        if len(details["not_executable"]) < 20:
                            details["not_executable"].append(str(path))
                        else:
                            details["not_executable_omitted"] += 1
            except OSError:
                truncate("entry_unreadable", path)
    result["candidates"] = sorted(found)
    return finish()


def scan_dwarfstar_roots(roots, *, max_depth=6, max_entries=50_000):
    """Scan explicit roots with one shared entry budget; never also scan home."""
    roots = list(dict.fromkeys(Path(path).expanduser().absolute() for path in roots))
    if not 1 <= len(roots) <= 32:
        raise ValueError("Specify between one and 32 distinct engine directories")
    if type(max_entries) is not int or max_entries < 1:
        raise ValueError("max_entries must be a positive integer")
    result = {"candidates": [], "truncated": False, "roots": [],
              "truncation_reasons": [], "truncation_details": [], "truncation_details_omitted": 0,
              "not_executable": [], "not_executable_omitted": 0,
              "counts": {"entries_seen": 0, "directories_scanned": 0, "candidates": 0, "not_executable": 0},
              "limits": {"max_depth": max_depth, "max_entries": max_entries}}
    remaining = max_entries
    scanned = set()
    for root in roots:
        try:
            identity = root.resolve(strict=True)
        except (OSError, RuntimeError):
            identity = root
        if identity in scanned:
            continue
        scanned.add(identity)
        if remaining <= 0:
            result["roots"].append({"path": str(root), "resolved_path": None})
            result["truncated"] = True
            if "entry_limit" not in result["truncation_reasons"]:
                result["truncation_reasons"].append("entry_limit")
            if len(result["truncation_details"]) < 20:
                result["truncation_details"].append({"reason": "entry_limit", "path": str(root)})
            else:
                result["truncation_details_omitted"] += 1
            continue
        part = scan_dwarfstar(root, max_depth=max_depth, max_entries=remaining,
                              detailed=True, allow_root_symlink=True)
        remaining -= part["counts"]["entries_seen"]
        result["truncated"] |= part["truncated"]
        result["roots"].extend(part["roots"])
        result["candidates"].extend(part["candidates"])
        for reason in part["truncation_reasons"]:
            if reason not in result["truncation_reasons"]:
                result["truncation_reasons"].append(reason)
        for field in ("truncation_details", "not_executable"):
            room = 20 - len(result[field])
            result[field].extend(part[field][:room])
            result[field + "_omitted"] += part[field + "_omitted"] + max(0, len(part[field]) - room)
        for field, value in part["counts"].items():
            result["counts"][field] += value
    result["candidates"] = sorted(set(result["candidates"]))
    result["counts"]["candidates"] = len(result["candidates"])
    return result
