"""Identify installed engine candidates from Filegnos without running commands."""
from __future__ import annotations

import os
from pathlib import Path
import stat


# A CLI, an agent and a managed inference server can belong to the same
# installation. Keep their roles separate even if only one file was indexed.
_PROGRAMS = {
    "ds4-server": ("dwarfstar", "server"),
    "ds4": ("dwarfstar", "cli"),
    "ds4-agent": ("dwarfstar", "agent"),
    "dwarfstar": ("dwarfstar", "cli"),
    "omlx": ("omlx", "server"),
    "omlx-cli": ("omlx", "server"),
    "unsloth": ("unsloth", "server"),
    "opencode": ("opencode", "client"),
    "ollama": ("ollama", "cli"),
    "llama-server": ("llama.cpp", "server"),
    "llama-cli": ("llama.cpp", "cli"),
    "vllm": ("vllm", "cli"),
    "mlx_lm": ("mlx_lm", "cli"),
    "mlx_lm.server": ("mlx_lm", "server"),
}
_SELECTABLE = {"ds4-server", "omlx", "omlx-cli", "unsloth", "opencode"}
_WINDOWS = os.name == "nt"
_WINDOWS_SUFFIXES = {".exe", ".com", ".bat", ".cmd"}


def _candidates(index):
    yield from index.search(category="inference_engine_candidate")
    # Filegnos v1 doesn't classify these names as engines. Filter by its
    # indexed categories to avoid retrieving whole .unsloth/.opencode trees.
    # Enrichment retains scripts as candidates and promotes ELF/PE to program.
    for query in ("ds4", "omlx-cli", "opencode", "unsloth", "mlx_lm.server"):
        for category in ("program_candidate", "program"):
            yield from index.search(query, category=category)


def _unlinked(path):
    # A formerly indexed directory may now point outside the allowed tree.
    # Inspect ancestors from the top, stopping before traversing a link.
    try:
        for component in (*reversed(path.parents), path):
            info = component.lstat()
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return False
    except OSError:
        return False
    return True


def scan(index, *, roots=None) -> list[dict]:
    """Return current indexed candidates in the requested scope, or all scopes.

    Selectable means the file has a supported command name and role. Discovery
    still checks engine-specific requirements before suggesting a launch.
    """
    if roots is not None:
        roots = tuple(Path(root).expanduser().absolute() for root in roots)
        if not roots:
            return []
    found = {}
    for path, node in _candidates(index):
        if path in found or node.get("kind") != "file":
            continue
        if roots is not None and not any(path.is_relative_to(root) for root in roots):
            continue
        suffix = path.suffix.lower() if path.suffix.lower() in _WINDOWS_SUFFIXES else ""
        name = path.stem.lower() if suffix else path.name.lower()
        if name not in _PROGRAMS or any(ord(char) < 32 or ord(char) == 127 for char in str(path)):
            continue
        if not _unlinked(path) or not index.current_file(path, node):
            continue
        engine, role = _PROGRAMS[name]
        if (name == "omlx" and path.parent.name.lower() == "macos"
                and path.parent.parent.name.lower() == "contents"
                and path.parent.parent.parent.suffix.lower() == ".app"):
            role = "gui"
        # Windows access(X_OK) alone accepts ordinary files. Batch wrappers
        # need a shell and cannot serve as direct SMoA launch commands.
        executable = os.access(path, os.X_OK) and (bool(suffix) if _WINDOWS else not suffix)
        found[path] = {
            "engine": engine, "path": str(path), "role": role, "source": "filegnos",
            "executable": executable,
            "selectable": executable and name in _SELECTABLE and role != "gui"
                          and suffix not in {".bat", ".cmd"},
        }
    return [found[path] for path in sorted(found)]
