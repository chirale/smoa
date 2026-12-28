"""Check Filegnos command candidates against the current host and SMoA launch policy."""
from __future__ import annotations

import os
from pathlib import Path
import stat

import omlx_installation


# Default launch commands and the one alternative supported by our adapters.
# Newly recognized Filegnos programs stay inventory-only until supported here.
BIN = {"unsloth": "unsloth", "omlx": "omlx", "dwarfstar": "ds4-server", "opencode": "opencode"}


def _supported(engine, role, name):
    expected = "client" if engine == "opencode" else "server"
    return role == expected and (name == BIN.get(engine) or (engine == "omlx" and name == "omlx-cli"))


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
    for path, node in index.engines():
        if path in found or node.get("kind") != "file":
            continue
        if roots is not None and not any(path.is_relative_to(root) for root in roots):
            continue
        name = path.name.lower()
        if any(ord(char) < 32 or ord(char) == 127 for char in str(path)):
            continue
        if not _unlinked(path) or not index.current_file(path, node):
            continue
        engine, role = node["engine"], node["role"]
        executable = os.access(path, os.X_OK)
        found[path] = {
            "engine": engine, "path": str(path), "role": role, "source": "filegnos",
            "executable": executable,
            "selectable": executable and _supported(engine, role, name),
        }
        if engine == "omlx" and found[path]["selectable"]:
            cli = omlx_installation.inspect_cli(path, Path.home())
            if not cli["available"]:
                found[path].update(selectable=False, unavailable_reason=cli["reason"])
    return [found[path] for path in sorted(found)]
