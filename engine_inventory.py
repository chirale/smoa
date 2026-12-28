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
    "mlx_lm.chat": ("mlx_lm", "cli"),
    "mlx_lm.generate": ("mlx_lm", "cli"),
    "mlx_lm.server": ("mlx_lm", "server"),
    "mlx_lm.server_v2": ("mlx_lm", "server"),
    "splash": ("splash", "unclassified"),
}
PROGRAM_NAMES = tuple(_PROGRAMS)
_SELECTABLE = {"ds4-server", "omlx", "omlx-cli", "unsloth", "opencode"}

# Direct input containers only. Optional conversion tools, plugins and external
# backends are not established by finding a command. In particular, oMLX
# requires a separate engine for GGUF and Ollama store blobs are not inputs.
_FORMATS = {
    "dwarfstar": ("gguf",),
    "llama.cpp": ("gguf",),
    "unsloth": ("gguf", "safetensors"),
    "omlx": ("safetensors",),
    "mlx_lm": ("safetensors",),
    "vllm": ("safetensors",),
}


def accepts_format(engine, model):
    """A necessary static check. Architecture, build and device support remain unknown."""
    return (model.get("complete") is True and model.get("selectable", True) is True
            and not model.get("store") and not model.get("missing_config")
            and model.get("role") in (None, "weights")
            and model.get("download_status") != "incomplete"
            and model.get("format") in _FORMATS.get(engine, ()))


def annotate_models(engines, models):
    """Match the full index before truncating a view, keeping each executable visible."""
    candidates = set()
    stores = set()
    for row in engines:
        engine = row["engine"]
        usable = row["executable"] and row["role"] in ("server", "cli")
        if engine in ("dwarfstar", "omlx", "unsloth"):
            usable = usable and row["role"] == "server" and row["selectable"]
        if usable and engine == "ollama":
            stores.add(engine)
        row["model_formats"] = list(_FORMATS.get(engine, ())) if usable else []
        if row["model_formats"]:
            candidates.add(engine)
    for model in models:
        model["format_candidates"] = sorted(e for e in candidates if accepts_format(e, model))
        if model.get("store"):
            model["store_engine_present"] = model["store"] in stores


def _candidates(index):
    yield from index.search(category="inference_engine_candidate")
    # Filegnos v1 doesn't classify these names as engines. Filter by its
    # indexed categories to avoid retrieving whole .unsloth/.opencode trees.
    # Enrichment can promote binary executables to the program category.
    for query in ("ds4", "omlx-cli", "opencode", "unsloth", "mlx_lm.", "splash"):
        for category in ("program_candidate", "program"):
            yield from index.search(query, category=category)


def _unlinked(path):
    # A formerly indexed directory may now point outside the allowed tree.
    # Inspect ancestors from the top, stopping before traversing a link.
    try:
        for component in (*reversed(path.parents), path):
            info = component.lstat()
            if stat.S_ISLNK(info.st_mode):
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
        name = path.name.lower()
        if name not in _PROGRAMS or any(ord(char) < 32 or ord(char) == 127 for char in str(path)):
            continue
        if not _unlinked(path) or not index.current_file(path, node):
            continue
        engine, role = _PROGRAMS[name]
        if (name == "omlx" and path.parent.name.lower() == "macos"
                and path.parent.parent.name.lower() == "contents"
                and path.parent.parent.parent.suffix.lower() == ".app"):
            role = "gui"
        executable = os.access(path, os.X_OK)
        found[path] = {
            "engine": engine, "path": str(path), "role": role, "source": "filegnos",
            "executable": executable,
            "selectable": executable and name in _SELECTABLE and role != "gui",
        }
    return [found[path] for path in sorted(found)]
