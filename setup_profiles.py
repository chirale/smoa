"""Build Metal profiles from local evidence without starting an engine."""
from __future__ import annotations

from argparse import Namespace
from collections import Counter
from pathlib import Path
import re
import shlex
import tempfile

import ai_inventory
import credential_setup
import discovery
import engine_inventory
from filegnos_inventory import IndexCoverageError
import local_providers
import model_inventory
import setup_tools
import setup_validation


def _binaries(inventory, overrides):
    """Keep normal PATH precedence and use only unique indexed fallbacks."""
    home = Path.home()
    result = {}
    for engine in discovery.BIN:
        command = discovery.binary(engine, home, overrides)
        if not command:
            paths = [row["path"] for row in inventory["engines"]
                     if row["engine"] == engine and row["selectable"]]
            command = discovery.pick(paths)
            if len(paths) > 1:
                print(f"Multiple executables for {engine}. Choose one with --bin {engine}=PATH.")
        if command:
            result[engine] = command
    return result


def _exact(model, route):
    # A containing directory or HF repository can hold many GGUF variants.
    # Only the actual filename or a split set's common label identifies one.
    if model["format"] == "gguf":
        path = Path(model["path"])
        ids = [path.name, path.stem, *model["aliases"][:1]]
    else:
        ids = model["aliases"]
    return route["server_id"].casefold() in {name.casefold() for name in ids}


def _assignments(values):
    aliases = [item.partition("=")[0] for item in values]
    if any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", alias) for alias in aliases):
        raise ValueError("Use simple profile names in --select and --route.")
    return discovery.pairs(values, aliases)


def _bindings(models, providers, bins, selections, routes):
    """Accept an exact one-to-one pairing or an explicit local override."""
    examples = discovery.config_template()["profiles"]
    selected, bound = _assignments(selections), _assignments(routes)
    weights = {model["path"]: model for model in models}
    pairs = {}
    for alias in sorted(selected.keys() | bound.keys()):
        engine = examples.get(alias, {}).get("engine")
        path = str(discovery.abs_path(selected[alias])) if alias in selected else None
        # A supplied GGUF is a single explicit file, even with an empty index.
        if path and path not in weights and Path(path).suffix.lower() == ".gguf":
            weights.update((model["path"], model) for model in model_inventory.scan([Path(path)]))
        matches = []
        for route in providers:
            if alias in bound and discovery.oc_key(route) != bound[alias]:
                continue
            service = engine or route["engine"]
            if service not in bins or route["engine"] not in (service, None) or (
                    route["engine"] is None and alias not in bound):
                continue
            for model in weights.values():
                if path and model["path"] != path:
                    continue
                if engine_inventory.accepts_format(service, model) and (
                        (path and alias in bound) or _exact(model, route)):
                    matches.append((service, model["path"], discovery.oc_key(route)))
        if len(matches) != 1:
            raise ValueError(f"Cannot resolve {alias}. Check the executable, --select {alias}=PATH "
                             f"and --route {alias}=PROVIDER/MODEL.")
        pairs[alias] = matches[0]
    if pairs:
        # Explicit selections define the requested scope. Do not silently add
        # unrelated engines, routes or example profiles to the user's list.
        return pairs

    candidates = []
    for route in providers:
        engine = route["engine"]
        if engine not in bins:
            if engine:
                print(f"No usable server selected for {discovery.oc_key(route)}. Check --bin {engine}=PATH.")
            continue
        matches = [model for model in models
                   if engine_inventory.accepts_format(engine, model) and _exact(model, route)]
        if len(matches) == 1:
            candidates.append((engine, matches[0], discovery.oc_key(route)))
        elif len(matches) > 1:
            print(f"Ambiguous weights for {discovery.oc_key(route)}. Use --select and --route together.")
        else:
            print(f"No exact weights for {discovery.oc_key(route)}. To confirm a different ID, "
                  "use --select and --route together.")
    counts = Counter((engine, model["path"]) for engine, model, _ in candidates)
    for engine, model, route in candidates:
        if counts[engine, model["path"]] != 1:
            print(f"Multiple routes for the same weights, including {route}. Use --select and --route together.")
            continue
        # The catalog supplies familiar labels only after an exact match.
        alias = discovery.pick([name for name, profile in examples.items()
                                if profile["engine"] == engine and discovery.belongs(name, discovery.names(model))])
        if not alias or alias in pairs:
            alias = re.sub(r"[^a-zA-Z0-9_.-]", "_", route)
            if alias in pairs:
                raise ValueError("Profile names collide. Use explicit --select and --route names.")
        pairs[alias] = (engine, model["path"], route)
    return pairs


def _draft(cfg, report, repo):
    """Only migrate incomplete, recognizable discovery examples for this project."""
    examples = discovery.config_template()
    profiles = cfg.get("profiles")
    if (not isinstance(profiles, dict) or not profiles or not profiles.keys() <= examples["profiles"].keys()
            or report.get("configured") is not False or not discovery.placeholder_fields(cfg)
            or not isinstance(report.get("profiles"), dict) or report["profiles"].keys() != profiles.keys()
            or cfg.get("repository") not in (str(repo), "CHANGE_REPOSITORY")
            or any(cfg.get(field) != examples[field] for field in ("backend", "platform"))
            or not isinstance(cfg.get("checks"), list)
            or any(not isinstance(cmd, list) or not cmd or not all(isinstance(arg, str) and arg for arg in cmd)
                   for cmd in cfg["checks"])
            or any(cfg.get(field, {}) not in ({}, examples[field]) for field in ("sequence", "fallbacks"))
            or any(not isinstance(row, dict) or row.get("engine") != examples["profiles"][name]["engine"]
                   or not isinstance(row.get("opencode_model"), str)
                   for name, row in profiles.items())):
        raise ValueError("Existing setup preserved. Review it with launcher-check or choose a new --out path.")
    return cfg, report


def _preserves_draft(old, details, cfg, report):
    for alias, previous in old["profiles"].items():
        row = details["profiles"][alias]
        if not isinstance(row, dict) or not isinstance(row.get("issues"), list):
            return False
        if row.get("selected") and row["selected"] != report["profiles"].get(alias, {}).get("selected"):
            return False
        current = cfg["profiles"].get(alias)
        route_pending = "CHANGE_" in previous["opencode_model"]
        start = previous.get("start")
        if not isinstance(start, list) or not start or not all(isinstance(arg, str) for arg in start):
            return False
        # A partial route or weight placeholder is not consent to switch
        # executables, including those shared with other active profiles.
        for service, command in (("opencode", previous.get("opencode_bin")), (previous["engine"], start[0])):
            if command and not discovery.placeholder_fields(command) and command != report["binaries"].get(service):
                return False
        if not current:
            # A matching example route alone can be left behind when neither
            # the engine nor the weights were available during discovery.
            if not route_pending and not (row.get("match") == "incomplete" and not row.get("selected")
                                          and previous["engine"] + "_missing" in row.get("issues", [])):
                return False
            continue
        for key, value in previous.items():
            if key == "start" or (route_pending and key == "port"):
                continue
            if not discovery.placeholder_fields(value) and value != current.get(key):
                return False
        if len(start) != len(current["start"]):
            return False
        for i, (before, after) in enumerate(zip(start, current["start"])):
            if route_pending and i and start[i - 1] in ("--port", "-p"):
                continue
            if not discovery.placeholder_fields(before) and before != after:
                return False
    return True


def _project_checks(repo, checks):
    if discovery.discover_checks(repo, checks):
        return checks
    # A test/ package alone could contain pytest functions. Save only a
    # recognized unittest invocation and never copy or evaluate arbitrary text.
    readme = repo / "README.md"
    if ((repo / "test/__init__.py").is_file() and any((repo / "test").glob("test_*.py"))
            and not readme.is_symlink() and readme.is_file()):
        with readme.open("rb") as stream:
            text = stream.read(1024 * 1024)
        if re.search(rb"(?m)(?:^|`)python3 (?:-B )?-m unittest discover(?: -v)?(?:`|$)", text):
            return ["python3 -B -m unittest discover"]
    raise ValueError("No project check detected. Supply --check COMMAND.")


def _configure(target, repo, inventory, checks, binaries, selections, routes, opencode_configs):
    target, details = setup_tools._profile_paths(target)
    original = {path: setup_tools._current(path) for path in (target, details)}
    previous, scaffold = None, False
    repo = discovery.repo_root(repo)
    if any(original.values()):
        if not all(original.values()):
            raise ValueError("Existing configuration or report has no matching sibling. Choose a new --out path.")
        cfg, data, result = setup_validation.load_and_validate(target, details, defer_auth=True)
        if result["valid"]:
            for path, identity in original.items():
                setup_tools._require_same(path, identity)
            print("Existing profile and report passed static validation and were preserved.")
            if cfg.get("repository") != str(repo):
                print("The saved profile belongs to a different project. Use a new --out path for this project.")
            elif any((checks, binaries, selections, routes, opencode_configs)):
                print("To use new setup options, choose a new --out path.")
            return True
        if cfg is None or data is None:
            raise ValueError("Unreadable setup files preserved. Choose a new --out path.")
        if "_setup" in cfg:
            setup_tools._scaffold(target, details)
            scaffold = True
        else:
            previous = _draft(cfg, data, repo)
            if not checks and cfg.get("repository") == str(repo) and cfg.get("checks"):
                checks = [shlex.join(command) for command in cfg["checks"]]

    if not (repo / ".git").exists():
        raise ValueError("Choose a Git project with --repo PATH.")
    checks = _project_checks(repo, checks)
    if inventory is None:
        inventory = ai_inventory.collect()
    bins = _binaries(inventory, discovery.pairs(binaries, discovery.BIN))
    if "opencode" not in bins:
        raise ValueError("OpenCode was not found. Use --bin opencode=PATH.")
    files = ([discovery.abs_path(path) for path in opencode_configs]
             if opencode_configs else local_providers.config_files(Path.home(), repo))
    providers = local_providers.read(files, compatible_only=True)
    if not providers:
        raise ValueError("No local OpenCode routes found. Check --opencode-config PATH.")
    pairs = _bindings(inventory["models"], providers, bins, selections, routes)
    if not pairs:
        raise ValueError("No unique engine, complete weights and exact route match. Check --bin, --select and --route.")
    if len(pairs) > 128:
        raise ValueError("More than 128 profiles found. Narrow the selection with --select and --route.")
    defaults = {row["engine"]: row["default"] for row in credential_setup.read_defaults(target)}
    template = dict(previous[0]) if previous else {}
    template.update(profiles={}, sequence={}, fallbacks={})
    for alias, (engine, _, route) in pairs.items():
        profile = template["profiles"][alias] = {"engine": engine}
        if engine in defaults:
            provider = next(row for row in providers if discovery.oc_key(row) == route)
            profile.update(port=provider["port"], opencode_model=route, auth_default=defaults[engine])
    with tempfile.TemporaryDirectory(prefix="smoa-setup-") as directory:
        stage = Path(directory).resolve()
        source, config, report = stage / "template.json", stage / "config.json", stage / "report.json"
        discovery.write_exclusive(source, template)
        args = Namespace(repo=repo, config=source, opencode_config=files, json=True, check=checks,
                         no_history=True, with_history=False, history=None, no_home_search=True,
                         defer_auth=True, models=[], bin=[f"{name}={path}" for name, path in bins.items()],
                         select=[f"{alias}={pair[1]}" for alias, pair in pairs.items()],
                         route=[f"{alias}={pair[2]}" for alias, pair in pairs.items()])
        cfg, data = discovery.discover(args)
        manual = _assignments(selections).keys() & _assignments(routes).keys()
        if any(row["match"] != "id" and alias not in manual for alias, row in data["profiles"].items()):
            raise ValueError("A model or route changed during discovery. Refresh the inventory and retry.")
        if previous and not _preserves_draft(*previous, cfg, data):
            raise ValueError("A previous selection could not be preserved. Review the draft or use a new --out path.")
        discovery.write_exclusive(config, cfg)
        discovery.write_exclusive(report, data)
        result = setup_tools.publish(config, report, target, replace_scaffold=scaffold,
                                     replace_existing=bool(previous), defer_auth=True,
                                     expected_destinations=original)
    if not result["published"]:
        raise ValueError(result["findings"][0]["action"])
    print("Published statically validated profiles: " + ", ".join(pairs))
    if result["backups"]:
        print("Previous configuration and report saved in private numbered backups.")
    return True


def configure(target, repo, *, inventory=None, checks=(), binaries=(), selections=(),
              routes=(), opencode_configs=()):
    """Keep the CLI/inventory usable even when no profile can be published."""
    try:
        return _configure(target, repo, inventory, checks, binaries, selections, routes, opencode_configs)
    except (OSError, ValueError, IndexCoverageError) as exc:
        print("Profile setup incomplete. " + ai_inventory._text(exc))
        return False
