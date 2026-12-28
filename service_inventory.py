"""Explain missing serve profiles without running discovery, setup or any engine."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import shlex

import ai_inventory
import discovery
import engine_inventory
from filegnos_inventory import FilegnosError, IndexCoverageError
import launcher_setup
import local_providers
import setup_profiles
import setup_validation


# Use catalog aliases so an explicit binding can also identify the engine of
# an OpenCode provider with a generic name.
_MANAGED = {
    "dwarfstar": ("DwarfStar", "GGUF", "D_M5N"),
    "unsloth": ("Unsloth Studio", "GGUF or safetensors", "U_MG15"),
    "omlx": ("oMLX", "safetensors", "X_I2M"),
}
_OTHER = {"ollama": "Ollama", "llama.cpp": "llama.cpp", "vllm": "vLLM", "mlx_lm": "MLX LM"}


def _saved_evidence(config):
    # A setup report may cover only the selected weights. Use it as evidence
    # of past detection, never as a complete inventory or a source of commands.
    try:
        report = setup_validation._read(launcher_setup.report_path(config))
    except (OSError, ValueError, RecursionError):
        return set(), set()
    seen = set()
    binaries = report.get("binaries")
    if isinstance(binaries, dict):
        seen.update(name for name, path in binaries.items() if setup_validation._absolute(path))
    hints = report.get("binary_hints")
    if isinstance(hints, dict):
        seen.update(name for name, paths in hints.items()
                    if isinstance(paths, list) and any(map(setup_validation._absolute, paths)))

    def engines(field):
        rows = report.get(field)
        if not isinstance(rows, list):
            return set()
        return {r["engine"] for r in rows if isinstance(r, dict) and isinstance(r.get("engine"), str)}

    return seen | engines("engines"), engines("local_providers")


def _model_help(engine, models, routes, saved_routes):
    _, fmt, alias = _MANAGED[engine]
    relevant = [r for r in routes if r["engine"] == engine]
    if not relevant:
        if engine in saved_routes:
            yield "The saved OpenCode route is missing from the current project. Use --opencode-config FILE."
        else:
            yield "No recognized local OpenCode route in the current project."
            yield f"Add a localhost provider named {engine} with its model ID, or use --opencode-config FILE."
    if models is None:
        return
    if not any(engine_inventory.accepts_format(engine, m) for m in models):
        yield f"No complete {fmt} weights in the index. Use --scan MODEL_DIR."
        return
    if relevant:
        matches = [setup_profiles.matching_weights(models, r) for r in relevant]
        counts = Counter(items[0]["path"] for items in matches if len(items) == 1)
        if 1 in counts.values():
            yield "An exact model and route match is available. Generate a new configuration."
            return
        if any(matches):
            yield "Multiple weights or routes match. Choose the exact pair."
        else:
            label = f'OpenCode ID {relevant[0]["server_id"]}' if len(relevant) == 1 else "the OpenCode model IDs"
            yield f"No exact {fmt} match for {label}."
    if relevant or any(r["engine"] is None for r in routes):
        route = discovery.oc_key(relevant[0]) if len(relevant) == 1 else "PROVIDER/MODEL"
        yield "Verify the pair first. Explicit selections limit setup to the specified profiles."
        yield f"  --select {alias}=WEIGHTS_PATH --route {alias}={route}"


def _setup_commands(config, cfg):
    target = launcher_setup.available_target(config)
    if not str(target).isprintable():
        target = Path("NEW.json")
    command = ["smoa", "prepare-setup"]
    repo = cfg.get("repository")
    if setup_validation._absolute(repo) and repo.isprintable() and "CHANGE_" not in repo:
        command.extend(["--repo", repo])
    yield "Use a new configuration. Add any needed options to the first command."
    yield "  " + shlex.join([*command, "--out", str(target)])
    yield "  " + shlex.join(["smoa", "serve", "--config", str(target)])


def guidance(config, cfg, configured, *, requested=None):
    """Return display-only hints. No reported executable or route is launchable here."""
    saved, saved_routes = _saved_evidence(config)
    try:
        inventory = ai_inventory.collect()
    except (FilegnosError, IndexCoverageError, OSError, ValueError):
        inventory = {"engines": [], "models": None, **ai_inventory.host()}
        yield "Current index unavailable. Showing saved and local commands only. Check smoa filegnos-check."
    commands = setup_profiles.resolve_binaries(inventory, {}, quiet=True)
    rows = inventory["engines"]
    current = set(commands) | {r["engine"] for r in rows}
    missing = (current | saved) - configured - {"opencode"}
    if requested is not None:
        missing.intersection_update({requested})

    if missing.intersection(_MANAGED):
        repo = cfg.get("repository")
        project = Path(repo) if setup_validation._absolute(repo) else Path.cwd()
        files = local_providers.config_files(Path.home(), project)
        routes = local_providers.read(files, compatible_only=True)
        yield "Detected but not configured (not selectable)"
        for engine, (name, _, _) in _MANAGED.items():
            if engine not in missing:
                continue
            yield f"  {name}" + (" (saved setup only)" if engine not in current else "")
            if engine not in commands:
                multiple = sum(r["engine"] == engine and r["selectable"] for r in rows) > 1
                reason = "Multiple servers found" if multiple else "No usable server in PATH or the index"
                yield f"    {reason}. Use --bin {engine}=/path/to/{discovery.BIN[engine]}"
            for line in _model_help(engine, inventory["models"], routes, saved_routes):
                yield "    " + line
        if "opencode" not in commands:
            yield "  Setup also needs OpenCode. Use --bin opencode=/path/to/opencode"
        yield from _setup_commands(config, cfg)

    others = [label for key, label in _OTHER.items() if key in missing]
    if others:
        yield "Inventory only (no managed server support): " + ", ".join(others)
    if "splash" in missing:
        yield "Splash runs through oMLX. Enable Splash in the model's oMLX settings, then use smoa serve splash."
    if inventory.get("runtime_supported") is False:
        yield "Configuring and running managed servers requires Apple Silicon and Metal."
