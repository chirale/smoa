"""Bind an explicit run configuration to the current, read-only Filegnos inventory.

This module never discovers configuration through shell history, scans a directory,
starts a program, loads weights, or resolves credentials.  A binding establishes
file/format eligibility; the runtime must still verify the loaded model and Metal.
"""
from __future__ import annotations

import copy
import math
import os
from pathlib import Path
import re

import ai_inventory
import credential_probe
import engine_inventory
import method


_ENGINES = {"dwarfstar", "omlx", "unsloth"}
_SECRET_FIELDS = {"apikey", "api_key", "token", "password", "authorization", "access_token",
                  "refresh_token", "secret", "secret_key", "headers", "environment", "env"}
_SECRET_OPTIONS = {"--api-key", "--apikey", "--token", "--password", "--key", "--auth",
                   "--authorization", "--header", "--headers", "--access-token", "--secret-key"}


def _secret_field(name):
    normalized = name.casefold().replace("-", "_")
    return normalized in _SECRET_FIELDS or normalized.endswith(("_api_key", "_password", "_secret", "_token"))


def validate_payload(config: dict) -> None:
    """Reject raw credential configuration before it enters Temporal history.

    This validates configuration fields and command arguments, not arbitrary
    prompt prose or source code.  Supported authentication uses reference names;
    only the documented public engine defaults may be stored as literal values.
    No Filegnos query, credential resolution or filesystem access is performed.
    """
    if not isinstance(config, dict):
        raise ValueError("Run configuration must be an object")

    def command(argv):
        if not isinstance(argv, list):
            return  # The execution/schema validator reports malformed commands.
        for word in argv:
            if not isinstance(word, str):
                continue
            flag = word.partition("=")[0].casefold().replace("_", "-")
            name, sep, _ = word.partition("=")
            if (flag in _SECRET_OPTIONS or (sep and not name.startswith("-") and _secret_field(name))
                    or re.match(r"(?i)^authorization\s*:", word)
                    or re.search(r"(?i)(?:^|\s)--(?:api[-_]key|password|token|secret[-_]key)(?:=|\s)", word)):
                raise ValueError("Raw credential command arguments are not allowed; use credential references")

    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if not isinstance(key, str):
                    raise ValueError("Configuration must contain only finite JSON values")
                if _secret_field(key):
                    raise ValueError("Raw credential fields are not allowed; use key_env or opencode_auth references")
                if key == "key_env" and (not isinstance(child, str)
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", child)):
                    raise ValueError("key_env must name an environment variable, not contain a credential")
                if key == "auth_default" and child != credential_probe.DEFAULTS.get(value.get("engine")):
                    raise ValueError("auth_default must be the documented public default for the engine")
                if key == "start":
                    command(child)
                elif key == "checks" and isinstance(child, list):
                    for argv in child:
                        command(argv)
                elif key == "opencode_auth":
                    if (not isinstance(child, dict) or set(child) != {"files", "provider", "model", "port"}
                            or not isinstance(child.get("files"), list) or not child["files"]
                            or not all(isinstance(path, str) and Path(path).is_absolute()
                                       and "\0" not in path for path in child["files"])
                            or not isinstance(child.get("provider"), str) or not child["provider"]
                            or "/" in child["provider"] or not isinstance(child.get("model"), str)
                            or not child["model"] or type(child.get("port")) is not int
                            or child["port"] != value.get("port")
                            or child["provider"] + "/" + child["model"] != value.get("opencode_model")):
                        raise ValueError("opencode_auth must be an exact credential file/route reference")
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
        elif not (value is None or isinstance(value, (str, bool, int))
                  or isinstance(value, float) and math.isfinite(value)):
            raise ValueError("Configuration must contain only finite JSON values")

    walk(config)


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f"{label} must be a nonempty string without control characters")
    return value


def _argv(value, label):
    if (not isinstance(value, list) or not value
            or any(not isinstance(word, str) or not word or "\0" in word for word in value)):
        raise ValueError(f"{label} must be a nonempty argv list")
    return list(value)


def _path(value, label, *, cwd=None):
    value = _text(value, label)
    path = Path(value)
    if not path.is_absolute():
        if cwd is None:
            raise ValueError(f"{label} must be absolute, or relative to an explicit profile cwd")
        path = Path(cwd) / path
    # Normalize literal path components, without following a replacement symlink.
    # The inventory applies its own current-file and allowed-link checks.
    return str(Path(os.path.abspath(path)))


def _option(argv, names, label):
    values = []
    for pos, word in enumerate(argv[1:], 1):
        if word == "--":
            break
        name, sep, value = word.partition("=")
        if name not in names:
            continue
        if not sep:
            value = argv[pos + 1] if pos + 1 < len(argv) else ""
        if not value or value.startswith("-"):
            raise ValueError(f"{label} needs one literal option value")
        values.append(value)
    if len(values) != 1:
        raise ValueError(f"{label} needs exactly one of {', '.join(sorted(names))}")
    return values[0]


def _program(value, engine, rows, *, cwd=None):
    value = _text(value, f"{engine} command")
    role = "client" if engine == "opencode" else "server"
    eligible = [row for row in rows if row.get("engine") == engine and row.get("role") == role
                and row.get("executable") is True and row.get("selectable") is True]
    if "/" in value:
        path = _path(value, f"{engine} command", cwd=cwd)
        candidates = [row for row in eligible if row.get("path") == path]
    else:
        candidates = [row for row in eligible if Path(row["path"]).name == value]
    if len(candidates) != 1:
        raise ValueError(f"{engine} command must identify one current executable {role} in Filegnos; "
                         "index the intended directory and specify the exact executable path")
    return candidates[0]["path"]


def _model(profile, rows):
    engine, argv = profile["engine"], profile["start"]
    cwd = profile.get("cwd")
    selected = profile.get("model_path")
    if selected is not None:
        selected = _path(selected, "model_path", cwd=cwd)
    candidates = [row for row in rows if engine_inventory.accepts_format(engine, row)]
    if engine == "dwarfstar":
        launched = _path(_option(argv, {"-m", "--model"}, "DwarfStar weights"), "DwarfStar weights", cwd=cwd)
        if selected is not None and selected != launched:
            raise ValueError("model_path differs from the DwarfStar -m/--model selection")
        candidates = [row for row in candidates if row["path"] == launched]
    elif engine == "unsloth":
        launched = _path(profile.get("studio_model_path"), "studio_model_path", cwd=cwd)
        if selected is not None and selected != launched:
            raise ValueError("model_path differs from studio_model_path")
        profile["studio_model_path"] = launched
        candidates = [row for row in candidates if row["path"] == launched]
    else:
        directory = Path(_path(_option(argv, {"--model-dir"}, "oMLX model directory"),
                               "oMLX model directory", cwd=cwd))
        identifier = profile["model"]
        scoped = [row for row in candidates if Path(row["path"]).is_relative_to(directory)]
        candidates = [row for row in scoped
                      if Path(row["path"]).relative_to(directory).as_posix() == identifier]
        if not candidates:
            candidates = [row for row in scoped if identifier in row.get("aliases", [])]
        if len(candidates) != 1:
            raise ValueError("oMLX model ID must identify exactly one eligible model within --model-dir")
        if selected is not None:
            candidates = [row for row in candidates if row["path"] == selected]
    if len(candidates) != 1:
        raise ValueError(f"{engine} weights must identify one complete, selectable model in Filegnos; "
                         "check the exact launch path, model ID, format and indexed coverage")
    return candidates[0]


def _sequence(config):
    cycles = method.cycle_count(config.get("cycles", 2))
    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("profiles must contain at least one explicit model profile")
    for alias, profile in profiles.items():
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", alias):
            raise ValueError("Profile names must be simple identifiers")
        if not isinstance(profile, dict):
            raise ValueError(f"Profile {alias} must be an object")
    resolved = {}
    for field in ("sequence", "fallbacks"):
        mapping = config.get(field, {})
        if not isinstance(mapping, dict) or (field == "sequence" and not mapping):
            raise ValueError(f"{field} must map IPM phases to configured profile names")
        for phase, alias in mapping.items():
            method.split_phase(phase)
            if not isinstance(alias, str) or alias not in profiles:
                raise ValueError(f"{field} references an unknown profile")
        active = {}
        for phase in method.phases(cycles):
            template = phase if int(phase[1:]) <= 2 else phase[0] + "2"
            alias = mapping.get(phase, mapping.get(template))
            if alias is None:
                if field == "sequence":
                    raise ValueError(f"Missing model assignment for {phase}; specify {template} or {phase}")
            else:
                active[phase] = alias
        resolved[field] = active
    return cycles, resolved


def bind_config(config: dict) -> dict:
    """Return a detached, JSON-compatible config with exact indexed bindings.

    Only profiles used by the resolved cycle schedule or its fallbacks are bound.
    ``model_path`` is an optional additional constraint; legacy launch selections
    remain supported.  Secrets are never read: credential references are copied.
    The caller owns Git, platform, process, timeout and acceptance validation.
    """
    validate_payload(config)
    result = copy.deepcopy(config)
    cycles, mappings = _sequence(result)
    result.update(cycles=cycles, **mappings)
    _text(result.get("repository"), "repository")
    if not isinstance(result.get("brief"), str) or not result["brief"].strip() or "\0" in result["brief"]:
        raise ValueError("brief must contain the initial request")
    checks = result.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError("Specify at least one check command")
    result["checks"] = [_argv(command, "check command") for command in checks]
    inventory = ai_inventory.collect()
    active = set(result["sequence"].values()) | set(result["fallbacks"].values())
    bound = {}
    for alias in sorted(active):
        profile = result["profiles"][alias]
        engine = profile.get("engine")
        if engine not in _ENGINES:
            raise ValueError(f"Unsupported engine for profile {alias}")
        profile["model"] = _text(profile.get("model"), f"{alias}.model")
        route = _text(profile.get("opencode_model"), f"{alias}.opencode_model")
        if not re.fullmatch(r"[^\s/\x00-][^\s/\x00]*/[^\s\x00]+", route):
            raise ValueError(f"{alias}.opencode_model must be an explicit provider/model route")
        if type(profile.get("port")) is not int or not 1024 <= profile["port"] <= 65535:
            raise ValueError(f"{alias}.port must be an integer from 1024 to 65535")
        cwd = profile.get("cwd")
        if cwd is not None:
            cwd = _path(cwd, f"{alias}.cwd")
            if not Path(cwd).is_dir():
                raise ValueError(f"{alias}.cwd must be an existing directory")
            profile["cwd"] = cwd
        profile["start"] = _argv(profile.get("start"), f"{alias}.start")
        profile["start"][0] = _program(profile["start"][0], engine, inventory["engines"], cwd=cwd)
        profile["opencode_bin"] = _program(profile.get("opencode_bin", "opencode"), "opencode",
                                           inventory["engines"], cwd=cwd)
        model = _model(profile, inventory["models"])
        profile["model_path"] = model["path"]
        profile["_binding"] = {"source": "filegnos", "engine_path": profile["start"][0],
                               "model_path": model["path"], "format": model["format"],
                               "bytes": model["bytes"], "runtime_verified": False}
        bound[alias] = profile
    result["profiles"] = bound
    result["_catalog"] = {"kind": inventory["kind"], "runtime_verified": False,
                          "checkpoint_count": inventory["filegnos"]["checkpoint_count"]}
    return result
