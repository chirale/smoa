"""Local discovery via Filegnos. No shell, inference or history lines written to files."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys

import ai_inventory
import engine_inventory
import history_hints
import diagnostics
import discovery_summary
import executable_inventory
import filegnos_inventory
import path_inventory
import local_providers
import credential_store
import credential_probe
import model_catalog
import model_inventory
import setup_prompt
import setup_scaffold
import omlx_installation

BIN = {"unsloth":"unsloth", "omlx":"omlx", "dwarfstar":"ds4-server", "opencode":"opencode"}
FAMILIES = model_catalog.families()


def add_command(modes):
    p = modes.add_parser("discover", help="Generate mac.json locally without starting services")
    add_sources(p)
    p.add_argument("--out", type=Path, default=Path("mac.json"), help="New output file, default: mac.json")
    p.add_argument("--inventory-only", action="store_true", help="Print the JSON report without creating files")
    p.add_argument("--json", action="store_true", help="Write the candidate and report, printing only JSON diagnostics")
    p.add_argument("--summary", action="store_true", help="Bound stdout to a compact discovery summary; requires --inventory-only or --json")


def add_sources(p):
    p.add_argument("--repo", type=Path, help="Git repository directory")
    p.add_argument("--config", type=Path, help="Candidate profile template; sequence is optional and examples are replaced")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--history", action="append", type=Path, help="Authorize only the specified file; repeatable")
    g.add_argument("--with-history", action="store_true", help="Authorize local history for this invocation")
    g.add_argument("--no-history", action="store_true", help="Automatic discovery only, without history")
    g.add_argument("--assistant-setup", action="store_true", help="Create a placeholder scaffold, print the installation prompt and pause")
    p.add_argument("--models", action="append", type=Path, default=[], help="Additional model directory indexed by Filegnos; repeatable")
    p.add_argument("--engine-dir", action="append", type=Path, default=[], metavar="PATH",
                   help="Search DwarfStar executables recursively in this explicit directory instead of home; repeatable, metadata only")
    p.add_argument("--no-home-search", action="store_true",
                   help="Skip the recursive DwarfStar fallback in home. Explicit --engine-dir still works")
    p.add_argument("--opencode-config", action="append", type=Path, help="Alternative JSON/JSONC configuration")
    p.add_argument("--bin", action="append", default=[], metavar="SERVICE=EXECUTABLE", help="Explicit executable")
    p.add_argument("--command", action="append", default=[], metavar="NAME", help="Look up this command across PATH even when the inventory is truncated; does not execute it")
    p.add_argument("--path-dir", action="append", type=Path, default=[], help="Additional command directory, before the current PATH; repeat to preserve the launching terminal's PATH")
    p.add_argument("--select", action="append", default=[], metavar="PROFILE=PATH", help="Bind model weights to a profile")
    p.add_argument("--route", action="append", default=[], metavar="PROFILE=PROVIDER/MODEL", help="Select a local OpenCode route")
    p.add_argument("--check", action="append", default=[], help="Explicit test command without a shell; repeatable")



def choose_sources(args, *, target=None):
    """One choice per invocation. Neither the program nor the report stores permission."""
    def assistant_handoff():
        if getattr(args, "inventory_only", False):
            raise ValueError("--assistant-setup cannot be combined with --inventory-only")
        if getattr(args, "json", False):
            raise ValueError("--assistant-setup cannot be combined with --json")
        destination = abs_path(target or getattr(args, "out", Path("mac.json")))
        inventory_only = not ai_inventory.host()["runtime_supported"]
        if not inventory_only:
            setup_scaffold.create(destination, abs_path(args.repo or Path.cwd()))
        prompt = setup_prompt.render(source=Path(__file__).with_name("smoa.py"),
                                     inventory_only=inventory_only,
                                     interpreter=sys.executable,
                                     repo=abs_path(args.repo or Path.cwd()), target=destination)
        print("\nCopy this block into a local assistant with file access:")
        print("--- BEGIN SMOA SETUP PROMPT ---\n" + prompt + "\n--- END SMOA SETUP PROMPT ---")
        if not inventory_only:
            print(f"\nSetup scaffold ready; configuration awaits the assistant. After it saves the validated configuration, "
                  f"rerun your launcher with this explicit configuration: {destination}")
        else:
            print("Inventory setup prompt ready. No Metal configuration created.")
        return False

    if getattr(args, "assistant_setup", False):
        return assistant_handoff()
    if args.history or args.with_history or args.no_history:
        return True
    args.no_history = True
    if not sys.stdin.isatty() or getattr(args, "json", False):
        return True
    print(
        "\nHow should SMoA discover local services and models?\n\n"
        + ("  1  Configure with your preferred assistant (recommended) [Enter]\n"
           "     Open a graphical harness with file/terminal tools and your preferred engine/model.\n"
           "     Copy the installation prompt and continue the setup inside that harness.\n"
           if not getattr(args, "inventory_only", False) else
           "  1  Automatic discovery without reading history [Enter]\n") +
        "  2  Also allow history access for this invocation\n"
        "     Look for Unsloth Studio, oMLX, DwarfStar and OpenCode launches in zsh and bash history.\n"
        "     May save paths, ports and model IDs. Does not copy the original lines.\n"
        + ("  3  Automatic discovery without reading history\n"
           "     Look for executables, OpenCode configurations and model files.\n"
           if not getattr(args, "inventory_only", False) else "") +
        "  0  Cancel\n\n"
        "Everything stays local. No commands from history will be executed.",
        file=sys.stderr,
    )
    while True:
        print("Choice [1] > ", end="", file=sys.stderr, flush=True)
        try:
            choice = input().strip()
        except EOFError:
            print("\nOperation cancelled.",file=sys.stderr)
            return False
        if choice in ("", "1", "2"):
            if choice in ("", "1") and not getattr(args, "inventory_only", False):
                return assistant_handoff()
            args.no_history = choice != "2"
            args.with_history = choice == "2"
            return True
        if choice == "0":
            print("Operation cancelled.", file=sys.stderr)
            return False
        if choice == "3" and not getattr(args, "inventory_only", False):
            return True
        print("Choose 1, 2 or 0." if getattr(args, "inventory_only", False)
              else "Choose 1, 2, 3 or 0.", file=sys.stderr)


def history_sources(args, home):
    # Also protect direct discover() calls that bypass the wizard.
    if args.no_history or not (args.history or args.with_history):
        return [], []
    files = [abs_path(f) for f in args.history] if args.history else default_history(home)
    if args.history and any(not regular(f) or f.is_symlink() for f in files):
        raise ValueError("History file is missing or is not a regular file")
    return files, history_hints.collect(files, home)


def pairs(items, allowed):
    result = {}
    for value in items:
        key, sep, val = value.partition("=")
        if not sep or not val or key not in allowed or key in result:
            raise ValueError("Invalid or duplicate assignment. Allowed values: " + ", ".join(allowed))
        result[key] = val
    return result


def abs_path(x):
    return Path(os.path.abspath(Path(x).expanduser()))


def regular(path):
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except OSError:
        return False


def default_history(home):
    files = [home/".bash_history", home/".zsh_history"]
    if os.getenv("HISTFILE"):
        files.append(abs_path(os.environ["HISTFILE"]))
    for folder in (home/".zsh_sessions",home/".bash_sessions"):
        if folder.is_dir():
            files.extend(folder.glob("*.history"))
    def stamp(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0
    return sorted({f for f in files if regular(f)}, key=stamp)[-40:]


def omlx_settings(home):
    configured = os.environ.get("OMLX_BASE_PATH", "")
    base = Path(configured) if configured and Path(configured).is_absolute() else omlx_installation.base_path(home)
    f = base / "settings.json"
    if not regular(f) or f.stat().st_size>4_000_000:
        return []
    try:
        cfg = json.loads(f.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        return []
    if not isinstance(cfg,dict):
        return []
    dirs = []
    for group in (cfg, cfg.get("model"), cfg.get("models")):
        if not isinstance(group,dict):
            continue
        paths = group.get("model_dirs",[])
        for val in ([group.get("model_dir")] + (paths if isinstance(paths,list) else [])):
            if isinstance(val,str) and val.startswith(("/","~/")):
                dirs.append(abs_path(val))
    return list(dict.fromkeys(dirs))


def binary_candidates(engine, hints):
    """Existing entry points only; never execute a historical command or uv."""
    name = BIN[engine]
    candidates = set()
    for hint in hints:
        if hint["engine"] != engine:
            continue
        exe = Path(hint.get("exe", ""))
        if exe.is_absolute():
            candidates.add(exe)
            continue
        if hint.get("runner") == "uv-run":
            project = hint.get("project") or hint.get("cwd")
            if project:
                candidates.add(Path(project) / ".venv" / "bin" / name)
    return sorted(str(p) for p in candidates if regular(p) and os.access(p, os.X_OK)
                  and (engine != "omlx" or omlx_installation.inspect_cli(p, Path.home())["available"]))


def dwarfstar_servers(paths, *, include_siblings=False):
    """CLI/helper paths locate checkouts; only HTTP server candidates can serve."""
    candidates = set()
    for value in paths:
        path = Path(value)
        if path.name == "ds4-server" or path.name.startswith(("ds4-server-", "ds4-server.")):
            candidates.add(path)
        if include_siblings:
            candidates.add(path.with_name("ds4-server"))
    return sorted(str(p) for p in candidates if regular(p) and os.access(p, os.X_OK))


def placeholder_fields(value, prefix=""):
    """Report locations of draft settings without exposing their values."""
    if isinstance(value, dict):
        return [field for key, child in value.items()
                for field in placeholder_fields(child, f"{prefix}.{key}" if prefix else str(key))]
    if isinstance(value, list):
        return [field for index, child in enumerate(value)
                for field in placeholder_fields(child, f"{prefix}[{index}]")]
    return [prefix] if isinstance(value, str) and "CHANGE_" in value else []


def configuration_issues(cfg, *, include_project=True):
    """Aggregate known configuration gaps without launching services or reading history.

    Existing drafts cannot distinguish missing weights from ambiguous weights;
    that distinction is recorded by a fresh discovery, not guessed here.
    """
    if not isinstance(cfg, dict) or not isinstance(cfg.get("profiles"), dict) or not cfg["profiles"]:
        return {"config_invalid"}
    issues = set()
    if include_project:
        repository = cfg.get("repository")
        if not isinstance(repository, str) or "CHANGE_" in repository:
            issues.add("repository_missing")
        elif not (Path(repository).expanduser() / ".git").exists():
            issues.add("repository_missing")
        if not cfg.get("checks"):
            issues.add("checks_missing")
        elif not isinstance(cfg["checks"], list) or not all(
                isinstance(cmd, list) and cmd and all(isinstance(arg, str) and arg for arg in cmd)
                for cmd in cfg["checks"]):
            issues.add("config_invalid")
    for profile in cfg["profiles"].values():
        if not isinstance(profile, dict):
            issues.add("config_invalid")
            continue
        found = set()
        if (profile.get("engine") not in ("unsloth", "omlx", "dwarfstar")
                or not isinstance(profile.get("model"), str) or not profile["model"]
                or type(profile.get("port")) is not int or not 1024 <= profile["port"] <= 65535
                or not isinstance(profile.get("start"), list) or not profile["start"]
                or not all(isinstance(arg, str) and arg for arg in profile["start"])
                or not isinstance(profile.get("opencode_model"), str) or "/" not in profile["opencode_model"]):
            found.add("config_invalid")
        if placeholder_fields(profile):
            found.add("placeholders")
        if "CHANGE_" in str(profile.get("opencode_bin", "")):
            found.add("opencode_missing")
        reference = profile.get("opencode_auth")
        default = profile.get("auth_default")
        try:
            if default is not None and default != credential_probe.DEFAULTS.get(profile.get("engine")):
                found.add("credential_unavailable")
            if not default and not reference and profile.get("key_env"):
                value = credential_store.resolve(profile["key_env"])
                if value and (not value.strip() or not value.isascii()
                              or any(ord(char) < 32 or ord(char) == 127 for char in value)):
                    found.add("credential_unavailable")
            if not default and not reference and profile.get("key_env") and not credential_store.resolve(profile["key_env"]):
                repository = cfg.get("repository")
                repo = Path(repository).expanduser() if isinstance(repository, str) else Path.cwd()
                files = local_providers.config_files(Path.home(), repo)
                provider, _, model = profile.get("opencode_model", "").partition("/")
                reference = local_providers.credential_reference(files, dict(
                    provider=provider, model=model, port=profile.get("port")))
                if not reference:
                    found.add("env_missing")
            if reference:
                if (not isinstance(reference, dict) or reference.get("port") != profile.get("port")
                        or f'{reference.get("provider")}/{reference.get("model")}' != profile.get("opencode_model")):
                    found.add("credential_unavailable")
                else:
                    local_providers.resolve_credential(reference, default=default)
        except (ValueError, OSError, TypeError, AttributeError):
            found.add("credential_unavailable")
        if found:
            issues.update(found)
            if profile.get("engine") in ("unsloth", "omlx", "dwarfstar"):
                issues.add(profile["engine"] + "_affected")
    return issues


def diagnose(path):
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        issues = {"config_missing"}
    except (OSError, ValueError):
        issues = {"config_invalid"}
    else:
        issues = configuration_issues(cfg)
    print(diagnostics.format_report(issues))
    return diagnostics.encode(issues)


def binary(engine, home, overrides, hints=(), *, path_dirs=()):
    name = BIN[engine]
    if engine in overrides:
        candidate = abs_path(overrides[engine])
        if not regular(candidate) or not os.access(candidate,os.X_OK):
            raise ValueError(f"--bin {engine} requires an executable file")
        if engine == "omlx" and not omlx_installation.inspect_cli(candidate, home)["available"]:
            raise ValueError("--bin omlx requires an available server CLI, not a GUI, disk image or stale app shim")
        if engine == "dwarfstar" and candidate.name in {"ds4", "ds4-agent"}:
            raise ValueError("DwarfStar requires the HTTP server ds4-server, not the interactive CLI")
        return str(candidate)
    # Prefer the dedicated OpenCode install over same-name PATH wrappers. The
    # explicit --bin override above remains authoritative; no shell alias runs.
    if engine == "opencode":
        candidate = home / ".opencode/bin/opencode"
        if regular(candidate) and os.access(candidate, os.X_OK):
            return str(candidate)
    # Keep the caller's activated environment ahead of fallback locations.
    places = [Path(p).expanduser().absolute() for p in [*path_dirs, *os.get_exec_path()]]
    places += [Path("/opt/homebrew/bin"),Path("/usr/local/bin"),home/".local/bin",home/".opencode/bin"]
    for folder in dict.fromkeys(places):
        p = folder/name
        if regular(p) and os.access(p,os.X_OK) and (
                engine != "omlx" or omlx_installation.inspect_cli(p, home)["available"]):
            return str(p)
    if engine == "omlx":
        installed = omlx_installation.cli_candidates(home)
        if installed:
            return installed[0]
    # Authorized history may locate a virtualenv or an absolute executable not
    # on PATH. Multiple surviving candidates require an explicit --bin choice.
    candidates = binary_candidates(engine, hints)
    if engine == "dwarfstar":
        candidates = dwarfstar_servers(candidates, include_siblings=True)
        if len(candidates) == 1 and Path(candidates[0]).name != "ds4-server":
            return None  # A nonstandard server name still needs confirmation.
    return candidates[0] if len(candidates) == 1 else None


def find_dwarfstar(home, hints, *, interactive=False, engine_dirs=()):
    """Use a bounded metadata inventory, with confirmation for uncertain names."""
    inventory = (executable_inventory.scan_dwarfstar_roots(engine_dirs) if engine_dirs
                 else executable_inventory.scan_dwarfstar(home, detailed=True))
    names = {Path(h.get("relative_exe", h.get("exe", ""))).name
             for h in hints if h["engine"] == "dwarfstar"}
    if "ds4" in names:
        names.add("ds4-server")
    available = sorted(set(dwarfstar_servers(inventory["candidates"])) |
                       set(dwarfstar_servers(binary_candidates("dwarfstar", hints), include_siblings=True)))
    preferred = [path for path in available if Path(path).name in names]
    candidates = preferred or available
    selected = None
    if len(candidates) == 1 and not inventory["truncated"] and Path(candidates[0]).name == "ds4-server":
        selected = candidates[0]
    elif candidates and interactive:
        title = "DwarfStar executable candidates. Select the inference server:"
        if inventory["truncated"]:
            title += "\nSearch limit reached; this list may be incomplete."
        selected = _candidate_menu(title, candidates, str)
    return selected, inventory


def resolve_relative_history(hints, bins, home):
    """Resolve ./ds4 model paths only against the chosen existing executable.

    Do not infer a working directory from separate, possibly merged history
    records. The executable suffix must match its recorded relative path.
    """
    result = []
    for original in hints:
        hint = dict(original)
        relative = hint.get("relative_exe")
        selected = bins.get(hint["engine"])
        if hint["engine"] == "dwarfstar" and relative and selected:
            suffix = Path(relative)
            executable = Path(selected)
            if suffix.name == "ds4" and executable.name == "ds4-server":
                suffix = suffix.with_name("ds4-server")
            if (not suffix.is_absolute() and ".." not in suffix.parts
                    and suffix.parts and executable.is_absolute()
                    and executable.parts[-len(suffix.parts):] == suffix.parts):
                base = executable
                for _ in suffix.parts:
                    base = base.parent
                try:
                    if base.resolve().is_relative_to(home.resolve()):
                        hint.update(exe=str(executable), cwd=str(base), path_resolution="selected_executable")
                        for field in ("model_path", "model_dir"):
                            value = hint.get("relative_" + field)
                            if value:
                                target = (base / value).resolve()
                                if target.is_relative_to(home.resolve()) and allowed_root(target, home) and target.exists():
                                    hint[field] = str(target)
                except (OSError, RuntimeError):
                    pass  # An unreadable path or symlink loop remains unresolved.
        result.append(hint)
    return result


def same_dwarfstar_executable(historical, executable):
    historical = Path(historical)
    selected = Path(executable)
    if historical.name == "ds4" and selected.name == "ds4-server":
        historical = historical.with_name("ds4-server")
    try:
        return (historical.resolve() == selected.resolve() if historical.is_absolute()
                else historical.name == selected.name)
    except (OSError, RuntimeError):
        return False


def dwarfstar_launch_hint(hints, model, executable):
    """Use one launch for these exact weights and the selected server checkout."""
    if not model or not executable:
        return {}
    for hint in hints:  # Callers supply newest first; never merge launches.
        if hint.get("model_path") != model["path"]:
            continue
        if hint.get("relative_exe") and not Path(hint.get("exe", "")).is_absolute():
            continue
        if same_dwarfstar_executable(hint.get("exe", ""), executable):
            return hint
    return {}


def key(text):
    return re.sub("[^a-z0-9]", "", text.lower())


def belongs(alias, names):
    for text in names:
        slug = key(text)
        for tag in FAMILIES.get(alias, ()):
            if slug == tag or slug == key(alias) or (len(tag)>4 and tag in slug):
                return True
    return False


def names(m):
    return [m["name"],Path(m["path"]).name,Path(m["path"]).stem,*m["aliases"]]


def oc_key(route):
    return route["provider"]+"/"+route["model"]


def exact(m, route):
    # Exact matches distinguish quantized variants of the same model family.
    ids = {x.casefold() for x in names(m) if x}
    ids |= {str(m["path"]).casefold()}
    return route["server_id"].casefold() in ids


def pick(items):
    return items[0] if len(items)==1 else None


def choose(alias, engine, weights, routes, hints, chosen, binding):
    """Do not resolve ambiguous variants by size, mtime or usage frequency."""
    ports = {h["port"] for h in hints if h.get("port",0)>=1024 and h["engine"]==engine}
    available = [r for r in routes if r["engine"]==engine or (
        r["engine"] is None and r["port"] in ports)]
    if binding:
        available = [r for r in routes if oc_key(r)==binding and r["engine"] in (None,engine)]
    pool = [m for m in weights if m["complete"] and m.get("selectable", True)
            and (m["format"]=="gguf" or engine!="dwarfstar")]
    if chosen:
        pool = [m for m in pool if Path(m["path"]) == abs_path(chosen)]
    else:
        pool = [m for m in pool if belongs(alias,names(m)) or any(
            exact(m,r) and (binding or belongs(alias,[r["model"],r["server_id"]])) for r in available)]
    if not binding:
        available = [r for r in available if belongs(alias,[r["model"],r["server_id"]])
                     or any(exact(m,r) for m in pool)]
    # Do not automatically pair different variants when IDs include quantization details.
    matches = [(m,r) for m in pool for r in available if exact(m,r)]
    if len(matches)==1:
        return *matches[0],pool,available,"id"
    m,r = pick(pool),pick(available)
    if m and r:
        if chosen and binding:
            return m,r,pool,available,"manual"
        naked = {key(t) for t in (*FAMILIES.get(alias, ()),alias)}
        if any(key(s.rsplit("/",1)[-1]) in naked for s in [r["server_id"]]):
            return m,r,pool,available,"family"
        # A plausible but unverified pair requires --select and --route.
        return m,None,pool,available,"needs confirmation"
    return m,r,pool,available,"incomplete"


def _candidate_menu(title, rows, label):
    print(f"\n{title}", file=sys.stderr)
    for index, row in enumerate(rows, 1):
        print(f"  {index}  {label(row)}", file=sys.stderr)
    print("  0  Leave this profile incomplete [Enter]", file=sys.stderr)
    while True:
        print("Choice [0] > ", end="", file=sys.stderr, flush=True)
        try:
            answer = input().strip()
        except EOFError:
            return None
        if answer in ("", "0"):
            return None
        if re.fullmatch(r"[0-9]+", answer) and 1 <= int(answer) <= len(rows):
            return rows[int(answer) - 1]
        print(f"Choose a number from 0 to {len(rows)}.", file=sys.stderr)


def choose_interactive(alias, engine, weights, routes, hints, chosen, binding):
    """Resolve ambiguous candidates only through explicit terminal choices."""
    result = choose(alias, engine, weights, routes, hints, chosen, binding)
    model, route, pool, available, match = result
    if model is not None and route is not None:
        return result
    if model is None and len(pool) > 1 and not chosen:
        def weight_label(row):
            detail = row.get("format", "unknown format")
            size = row.get("bytes")
            if isinstance(size, int) and size >= 0:
                detail += f", {size / 1024**3:.2f} GiB"
            return f'{row["path"]} ({detail})'
        selected = _candidate_menu(f"Multiple model weights for {alias}. Select the variant to use:",
                                   pool, weight_label)
        if selected is None:
            return result
        chosen = selected["path"]
        result = choose(alias, engine, weights, routes, hints, chosen, binding)
        model, route, pool, available, match = result
    if route is None and len(available) > 1 and not binding:
        selected = _candidate_menu(f"Multiple OpenCode routes for {alias}. Select the route to use:",
                                   available, lambda row: f'{oc_key(row)} (model {row["server_id"]}, port {row["port"]})')
        if selected is None:
            return result
        binding = oc_key(selected)
        result = choose(alias, engine, weights, routes, hints, chosen, binding)
        model, route, pool, available, match = result
    if match == "needs confirmation" and model is not None and len(available) == 1:
        candidate = available[0]
        print(f'\nWeights: {model["path"]}\nOpenCode: {oc_key(candidate)} '
              f'(model {candidate["server_id"]}, port {candidate["port"]})\n'
              "The identifiers differ. Confirm that these refer to the same model variant.\n"
              "Use this pair? [y/N] > ", end="", file=sys.stderr, flush=True)
        try:
            answer = input().strip().casefold()
        except EOFError:
            return result
        if answer in ("y", "yes"):
            return choose(alias, engine, weights, routes, hints, model["path"], oc_key(candidate))
    return result


def discover_checks(repo, options):
    if options:
        cmds = [shlex.split(s) for s in options]
        if not all(cmd and cmd[0] for cmd in cmds):
            raise ValueError("Empty test command")
        return cmds
    if (repo/"pytest.ini").is_file() or (repo/"conftest.py").is_file() or (
            (repo/"tests").is_dir() and any((repo/"tests").glob("test_*.py"))):
        return [["python3","-m","pytest","-q"]]
    return []


def repo_root(path):
    path = abs_path(path)
    if not path.is_dir():
        raise ValueError("--repo must be an existing directory")
    return next((d for d in (path,*path.parents) if (d/".git").exists()),path)


def allowed_root(d, home):
    # Do not implicitly extend the search to an entire volume or user directory.
    try:
        target=d.resolve()
        return (target != home.resolve() and target not in home.resolve().parents
                and target not in (Path('/Volumes'),Path('/Users')) and
                not (target.parent == Path('/Volumes') and target.is_dir()))
    except (OSError,RuntimeError):
        return False


def config_template(path=None):
    """Use catalog examples only when no user profile template was supplied."""
    cfg = json.loads(Path(__file__).with_name("mac.example.json").read_text(encoding="utf-8"))
    if path is None:
        return cfg
    source = abs_path(path)
    if not regular(source) or source.stat().st_size > 1024 * 1024:
        raise ValueError("Profile template is missing, invalid or exceeds the size limit")
    custom = json.loads(source.read_text(encoding="utf-8-sig"))
    if not isinstance(custom, dict):
        raise ValueError("Profile template must be an object")
    profiles = custom.get("profiles")
    sequence = custom.get("sequence", {})
    fallbacks = custom.get("fallbacks", {})
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("Profile template requires at least one profile")
    if not isinstance(sequence, dict):
        raise ValueError("Profile template sequence must be an object")
    if not isinstance(fallbacks, dict):
        raise ValueError("Profile template fallbacks must be an object")
    for assignments in (sequence, fallbacks):
        if any(not isinstance(alias, str) or alias not in profiles for alias in assignments.values()):
            raise ValueError("Profile template sequence/fallbacks reference an unknown profile")
    engine_defaults = {p["engine"]: p for p in cfg["profiles"].values()}
    resolved = {}
    for alias, profile in profiles.items():
        if (not isinstance(alias, str) or not alias.strip() or "=" in alias
                or not isinstance(profile, dict) or not isinstance(profile.get("engine"), str)
                or profile["engine"] not in engine_defaults):
            raise ValueError("Profile template requires named profiles with a supported engine")
        resolved[alias] = {**engine_defaults[profile["engine"]], **profile}
        if (resolved[alias].get("backend") != "metal"
                or type(resolved[alias].get("port")) is not int
                or not 1024 <= resolved[alias]["port"] <= 65535):
            raise ValueError("Profile template requires Metal profiles with unprivileged ports")
    cfg.update(custom)
    cfg.update(profiles=resolved, sequence=sequence, fallbacks=fallbacks)
    if cfg.get("platform") != "macos-apple-silicon" or cfg.get("backend") != "metal":
        raise ValueError("Profile template currently supports only Apple Silicon / Metal")
    return cfg


def discover(args):
    index = filegnos_inventory.Filegnos()
    with index.snapshot():
        return _discover(args, index)


def _discover(args, index):
    home = Path.home()
    repo = repo_root(args.repo or Path.cwd())
    cfg = config_template(getattr(args, "config", None))
    chosen = pairs(args.select,cfg["profiles"])
    bindings = pairs(args.route,cfg["profiles"])
    overrides = pairs(args.bin,BIN)
    engines = engine_inventory.scan(index, roots=getattr(args, "engine_dir", None) or None)
    indexed = {}
    for row in engines:
        if row["selectable"] and row["engine"] in BIN:
            path = Path(row["path"])
            if row["engine"] == "omlx" and not omlx_installation.inspect_cli(path, home)["available"]:
                row["selectable"] = False
                continue
            indexed.setdefault(row["engine"], []).append(row["path"])
    path_dirs = [str(path.expanduser().absolute()) for path in getattr(args, "path_dir", [])]
    # Inventory all exported commands, independently of profiles, history and
    # OpenCode routes. Named lookups survive search limits; hints are not a
    # declaration that an unfamiliar command is a supported inference engine.
    commands = path_inventory.scan(home, names=[*BIN.values(), "splash", *getattr(args, "command", [])],
                                   path_entries=[*path_dirs, *os.get_exec_path()])
    hist, hints = history_sources(args, home)
    bins = {engine: (binary(engine,home,overrides,hints,path_dirs=path_dirs) if path_dirs
                     else binary(engine,home,overrides,hints)) for engine in BIN}
    for engine, paths in indexed.items():
        # Preserve explicit bindings, PATH precedence and ambiguous installations.
        if not bins[engine] and len(paths) == 1:
            bins[engine] = paths[0]
    omlx_paths = [row["path"] for row in commands["commands"] if row["name"] == "omlx"]
    if bins["omlx"]:
        omlx_paths.append(bins["omlx"])
    installations = {"omlx": omlx_installation.cli_inventory(home, paths=omlx_paths)}
    executable_search = {}
    search_allowed = getattr(args, "engine_dir", None) or not getattr(args, "no_home_search", False)
    if search_allowed and not bins["dwarfstar"] and not indexed.get("dwarfstar") and any(
            p["engine"] == "dwarfstar" for p in cfg["profiles"].values()):
        bins["dwarfstar"], executable_search["dwarfstar"] = find_dwarfstar(
            home, hints, interactive=sys.stdin.isatty() and not (
                getattr(args, "inventory_only", False) or getattr(args, "json", False)),
            engine_dirs=getattr(args, "engine_dir", ()))
    hints = resolve_relative_history(hints, bins, home)
    configs = ([abs_path(f) for f in args.opencode_config] if args.opencode_config
               else local_providers.config_files(home,repo))
    if args.opencode_config and any(not regular(f) for f in configs):
        raise ValueError("OpenCode configuration is missing or is not a regular file")
    routes = local_providers.read(configs, compatible_only=True)
    roots = list(model_inventory.default_roots(home))
    mlx = [*model_inventory.default_roots(home, omlx_only=True), *omlx_settings(home)]
    for h in hints:
        if h["engine"]=="omlx" and h.get("model_dir"):
            mlx.append(Path(h["model_dir"]))
        if h.get("model_path"):
            p=Path(h["model_path"])
            if p.is_dir() or p.suffix.lower()==".gguf":
                roots.append(p)
    roots.extend(mlx)
    ds_roots=set()
    if bins["dwarfstar"]:
        base=Path(bins["dwarfstar"]).resolve().parent
        if base.name not in ("bin","sbin") and allowed_root(base, home):
            ds_roots.add(base)
    for h in hints:
        if h["engine"]=="dwarfstar" and h.get("cwd"):
            base=Path(h["cwd"])
            if allowed_root(base,home) and base.is_dir():
                ds_roots.add(base)
    for base in sorted(ds_roots):
        roots.extend([base/"models",base/"gguf",base/"weights"])
    explicit = [abs_path(p) for p in [*args.models, *chosen.values()]]
    roots.extend(explicit)
    roots=list(dict.fromkeys(abs_path(d) for d in roots if allowed_root(d,home) and d.exists()))
    # Keep explicit model scopes strict. A missing checkpoint for an unrelated
    # default or historical location should not block an indexed selection.
    weights = model_inventory.scan(roots, filegnos=index, adjacent=ds_roots, automatic=not explicit,
                                   optional_roots=set(roots).difference(explicit))
    observed={h["model_id"] for h in hints if h.get("model_id")}
    used_routes=sorted({oc_key(r) for r in routes if oc_key(r) in observed or r["server_id"] in observed})
    cfg.update(repository=str(repo),checks=discover_checks(repo,args.check))
    report={"platform":cfg["platform"],"backend":cfg["backend"],"backend_verified":False,
            "history_mode":"explicit" if args.history else ("included" if args.with_history else "excluded"),
            "history_files":len(hist),"matches_by_service":dict(Counter(h["engine"] for h in hints)),
            "binaries":bins,"binary_hints":{},"executable_search":executable_search,"roots":[str(r) for r in roots],
            "opencode_config_files": [str(path) for path in configs],
            "command_inventory": commands, "installations": installations,
            "models":weights,"local_providers":routes,"routes_seen_in_history":used_routes,"profiles":{},"missing":[]}
    report["filegnos"] = index.report()
    report["engines"] = engines
    report["host"] = ai_inventory.host()
    if getattr(args, "inventory_only", False):
        report["platform"] = report["host"]["platform"]
        report["backend"] = None
    issues = set()
    if not (repo/".git").exists():
        issues.add("repository_missing")
        report["missing"].append("Specify the Git repository with --repo")
        cfg["repository"]="CHANGE_REPOSITORY"
    if not cfg["checks"]:
        issues.add("checks_missing")
        report["missing"].append("Specify the check command with --check")
    if not bins["opencode"]:
        issues.add("opencode_missing")
        report["missing"].append("OpenCode executable is missing. Use --bin opencode=PATH")
    for engine in BIN:
        if not bins[engine]:
            alternatives = binary_candidates(engine, hints)
            alternatives = sorted(set(alternatives) | set(executable_search.get(engine, {}).get("candidates", [])))
            if engine == "dwarfstar":
                alternatives = sorted(set(dwarfstar_servers(executable_search.get(engine, {}).get("candidates", []))) |
                                      set(dwarfstar_servers(binary_candidates(engine, hints), include_siblings=True)))
            alternatives = set(alternatives) | set(indexed.get(engine, ()))
            if alternatives:
                report["binary_hints"][engine]=sorted(alternatives)

    for alias,p in cfg["profiles"].items():
        engine = p["engine"]
        previous_route = (p.get("port"), p.get("opencode_model"))
        # A new selection must not inherit credentials for an old route.
        p.pop("opencode_auth", None)
        chooser = choose_interactive if sys.stdin.isatty() and not (
            getattr(args, "inventory_only", False) or getattr(args, "json", False)) else choose
        m,r,models,possible,match = chooser(alias,engine,weights,routes,hints,chosen.get(alias),bindings.get(alias))
        info=report["profiles"][alias]={
            "match":match,"candidates":[x["path"] for x in models],
            "routes":[oc_key(x) for x in possible],"missing":[],"issues":[]}
        missing = info["missing"]
        if m:
            info["selected"]=m["path"]
            info["path_seen_in_history"]=any(h.get("model_path")==m["path"] for h in hints)
            info["path_resolved_from_executable"] = any(
                h.get("model_path") == m["path"] and h.get("path_resolution") == "selected_executable"
                for h in hints)
        else:
            info["issues"].append("weights_ambiguous" if len(models) > 1 else "weights_missing")
            missing.append(f"Model weights are missing or ambiguous. Use --select {alias}=PATH")
        if not r:
            info["issues"].append("pair_unconfirmed" if match == "needs confirmation" else
                                  "route_ambiguous" if len(possible) > 1 else "route_missing")
            missing.append(f"Route is missing or ambiguous. Check OpenCode or use --route {alias}=PROVIDER/MODEL")
        if not bins[engine]:
            info["issues"].append(engine + "_missing")
            if engine == "omlx" and any(row["command_exists"] or row["mounted_volume"]
                                        for row in installations["omlx"]):
                missing.append("No usable oMLX CLI is available. Inspect installations.omlx for the existing command, its target and mount dependency; then select a working CLI with --bin omlx=PATH.")
            else:
                missing.append(f"Executable is missing. Use --bin {engine}=PATH")
        seen=[h for h in reversed(hints) if h["engine"]==engine]
        recent = next((h["port"] for h in seen if h.get("port",0)>=1024),None)
        port = r["port"] if r else recent or p["port"]
        info["port_source"] = "OpenCode" if r else ("history" if recent else "default")
        if recent and r and port!=recent:
            info["history_port"]=recent
        p["port"]=port
        if r:
            p.update(model=r["server_id"],opencode_model=oc_key(r))
            credential = local_providers.credential_reference(configs, r)
            if credential:
                p["opencode_auth"] = credential
        else:
            p["model"]=p["opencode_model"]="CHANGE_ROUTE_"+alias
        if previous_route != (p["port"], p["opencode_model"]):
            p.pop("auth_default", None)
        p["opencode_bin"]=bins["opencode"] or "CHANGE_OPENCODE_BIN"
        exe=bins[engine] or "CHANGE_BIN_"+engine
        common=["--host","127.0.0.1","--port",str(port)]
        if engine=="unsloth":
            p["start"]=[exe,"studio","-H","127.0.0.1","-p",str(port)]
            if m:
                p["studio_model_path"]=m["path"]
        elif engine=="omlx":
            folder="CHANGE_MLX_DIR_"+alias
            if m:
                path=Path(m["path"])
                options=[d for d in reversed(mlx) if path!=d and path.is_relative_to(d)
                         and len(path.relative_to(d).parts)<=2 and allowed_root(d,home)]
                folder=str(next((d for d in options if r and path.relative_to(d).as_posix()==r["server_id"]),
                                options[0] if options else path.parent))
            base = os.environ.get("OMLX_BASE_PATH", "")
            base = Path(base) if base and Path(base).is_absolute() else omlx_installation.base_path(home)
            base_args = ["--base-path", str(base)] if base != home / ".omlx" else []
            p["start"]=[exe,"serve","--headless",*common,*base_args,"--model-dir",folder]
        else:
            launch_hint = dwarfstar_launch_hint(seen, m, bins[engine])
            launch_args = launch_hint.get("launch_args", [])
            if launch_hint.get("launch_args_unresolved"):
                launch_args = []
                info["launch_notes"] = ["Historical SSD/MTP options have an unresolved value; "
                                        "review the profile start command before probing."]
            elif any((h.get("launch_args") or h.get("launch_args_unresolved"))
                     and (not launch_hint or not h.get("model_path")) for h in seen):
                info["launch_notes"] = ["Historical SSD/MTP options could not be tied to these weights; "
                                        "review the profile start command before probing."]
            context=next((h["ctx"] for h in seen if h.get("ctx") and m and
                         h.get("model_path")==m["path"] and 512<=h["ctx"]<=131072),8192)
            if bins[engine]:
                historical_cwds = set()
                for h in seen:
                    if not h.get("cwd") or not Path(h.get("exe", "")).is_absolute():
                        continue
                    try:
                        if same_dwarfstar_executable(h["exe"], exe) and Path(h["cwd"]).is_dir():
                            historical_cwds.add(h["cwd"])
                    except (OSError, RuntimeError):
                        pass  # A stale historical symlink must not block a valid server.
                p["cwd"] = (next(iter(historical_cwds)) if len(historical_cwds) == 1
                            else str(Path(exe).resolve().parent))
            p["start"]=[exe,"-m",m["path"] if m else "CHANGE_GGUF","--metal",*launch_args,*common,"--ctx",str(context)]
    report["required_env"] = sorted({p["key_env"] for p in cfg["profiles"].values()
                                     if p.get("key_env") and not p.get("opencode_auth") and not p.get("auth_default")})
    report["env_missing"] = [k for k in report["required_env"] if not credential_store.available(k)]
    report["auth_missing"] = {}
    for alias, p in cfg["profiles"].items():
        profile_issues = report["profiles"][alias]["issues"]
        if p.get("key_env") in report["env_missing"] and not p.get("opencode_auth"):
            profile_issues.append("env_missing")
        if p.get("opencode_auth"):
            try:
                local_providers.resolve_credential(p["opencode_auth"], default=p.get("auth_default"))
            except ValueError as exc:
                report["auth_missing"][alias] = str(exc)
                profile_issues.append("credential_unavailable")
        if profile_issues:
            issues.update(profile_issues)
            issues.add(p["engine"] + "_affected")
    if issues and report["history_mode"] != "excluded":
        if not hist:
            issues.add("history_missing")
        elif not hints:
            issues.add("history_unrecognized")
    report["diagnostic_code"] = diagnostics.encode(issues)
    report["issues"] = diagnostics.decode(report["diagnostic_code"])
    report["configured"] = (not report["missing"] and not report["auth_missing"] and not report["env_missing"]
                            and all(not row["missing"] for row in report["profiles"].values()))
    report["roles_assigned"] = bool(cfg.get("sequence"))
    return cfg,report


def write_exclusive(path, content):
    # Private permissions. Do not replace an existing configuration or a link.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as file:
        json.dump(content,file,ensure_ascii=False,indent=2)
        file.write("\n")


def main(args):
    summary = getattr(args, "summary", False)
    if summary and not (args.inventory_only or getattr(args, "json", False)):
        raise ValueError("--summary requires --inventory-only or --json")
    if not args.inventory_only:
        target=abs_path(args.out)
        details=target.with_name(target.stem+".discovery.json")
        if any(os.path.lexists(p) for p in (target,details)) and not (
                getattr(args, "assistant_setup", False) and setup_scaffold.is_scaffold(target)):
            raise ValueError("File already exists. Choose a new name with --out")
    if not choose_sources(args, target=None if args.inventory_only else target):
        return
    cfg,report=discover(args)
    if args.inventory_only:
        if summary:
            print(json.dumps(discovery_summary.summarize(cfg, report), ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(report,indent=2,ensure_ascii=False))
        return
    publish(target,details,cfg,report,json_output=getattr(args, "json", False),summary=summary)


def publish(target,details,cfg,report, *, json_output=False, summary=False):
    target.parent.mkdir(parents=True,exist_ok=True)
    write_exclusive(target,cfg)
    write_exclusive(details,report)
    if json_output:
        if summary:
            print(json.dumps(discovery_summary.summarize(cfg, report, report_path=details),
                             ensure_ascii=False, separators=(",", ":")))
        else:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    print("History",report["history_mode"],"· Files found",report["history_files"])
    if report["history_mode"] != "excluded":
        matches = ", ".join(f"{name}: {count}" for name, count in report["matches_by_service"].items())
        print("Recognized history launches", matches or "none")
        if not report["matches_by_service"]:
            print("In your original zsh terminal, save pending history with fc -AI. "
                  "For a custom history file, pass --history PATH to discover.")
    print("Executables found", ", ".join(BIN[exe] for exe,path in report["binaries"].items() if path) or "none")
    for row in report.get("installations", {}).get("omlx", []):
        if row.get("command_exists") and not row["available"]:
            print(f"oMLX command found: {row['command_path']} | unavailable: {row['reason']}")
            if row.get("target_path"):
                print(f"  Target: {row['target_path']} | mount: {row.get('mount_point') or 'not required'}")
    if "filegnos" in report:
        source = report["filegnos"]
        print(f"Filegnos used {len(source['indexed_roots'])} indexed roots. Reused metadata for "
              f"{source['metadata_reused']} models. {source['freshness']}")
        if source["metadata_reused"]:
            print(source["metadata_note"])
    print(f"{len(report['models'])} models or variants on disk · {len(report['local_providers'])} local routes")
    for name,row in report["profiles"].items():
        print(f"{name}  " + (" | ".join(row["missing"]) or cfg["profiles"][name]["opencode_model"]))
        for note in row.get("launch_notes", []):
            print(f"  {note}")
    for item in report["missing"]:
        print(item)
    for engine, paths in report["binary_hints"].items():
        print(f"Executable candidates for {engine}; choose --bin {engine}=PATH:", ", ".join(paths))
    for engine, scan in report.get("executable_search", {}).items():
        if scan["truncated"]:
            print(f"Executable search limit reached for {engine}. Use --bin {engine}=PATH if needed.")
    if report["env_missing"]:
        print("Environment variables to set before probing", ", ".join(report["env_missing"]))
    for alias, problem in report.get("auth_missing", {}).items():
        print(f"OpenCode credentials for {alias}: {problem}")
    print("Configuration generated" if report["configured"] else "Incomplete draft",target)
    print("Inventory and diagnostics",details)
    print(diagnostics.format_report(report.get("issues", [])))
    if report["configured"]:
        if report.get("roles_assigned", True):
            print("No services started. Verify the profiles with probe.")
        else:
            print("No services started. Use benchmark to calibrate these candidates and confirm "
                  "their roles before using probe or run.")
    else:
        print("No services started. Complete the listed items before probing.")
