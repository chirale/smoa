"""Terminal-only credential choices for every supported service."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import sys

import credential_store
import local_providers
import omlx_installation

# Supported SMoA runtimes with user-configurable API authentication. Splash
# behind oMLX has a separate internal key managed by oMLX, not by this menu.
_NAMES = {"unsloth": "UNSLOTH_API_KEY", "omlx": "OMLX_API_KEY"}
_LABELS = {"unsloth": "Unsloth Studio", "omlx": "oMLX"}
_LIMIT = 4 * 1024 * 1024


def add_command(modes):
    p = modes.add_parser("credentials", help="Prepare API keys in the macOS Keychain")
    p.add_argument("--config", type=Path, help="Existing or future SMoA configuration")
    p.add_argument("--repo", type=Path, default=Path.cwd(), help="Project for local OpenCode routes")
    p.add_argument("--set", dest="set_name", metavar="NAME", help="Insert or rotate a key through hidden terminal input")
    p.add_argument("--all-supported", action="store_true",
                   help="Prepare all supported services with non-blocking default verification (also the default)")


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", value):
        raise ValueError("Invalid credential variable name; use a variable name, never a key value")
    return value


def _json(path):
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
            raise ValueError
        with path.open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError
        result = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise ValueError("Cannot inspect a bounded JSON configuration for credential setup") from None


def _selected(path):
    if path is None or not path.exists():
        return None
    try:
        profiles = _json(path).get("profiles")
        if not isinstance(profiles, dict) or len(profiles) > 128:
            raise ValueError
        return [p for p in profiles.values() if isinstance(p, dict) and p.get("engine") in _NAMES]
    except ValueError:
        print("The draft cannot supply service details yet; offering all supported services.", file=sys.stderr)
        return None


def _omlx_settings(profile, home):
    base = omlx_installation.base_path(home)
    override = os.environ.get("OMLX_BASE_PATH")
    if override and Path(override).is_absolute():
        base = Path(override)
    argv = profile.get("start", [])
    if isinstance(argv, list):
        for index, value in enumerate(argv):
            if value == "--base-path" and index + 1 < len(argv):
                candidate = argv[index + 1]
            elif isinstance(value, str) and value.startswith("--base-path="):
                candidate = value.partition("=")[2]
            else:
                continue
            if isinstance(candidate, str) and Path(candidate).is_absolute():
                base = Path(candidate)
    path = base / "settings.json"
    if not path.exists():
        return {}
    try:
        data = _json(path)
        auth = data.get("auth", {})
        if not isinstance(auth, dict) or not isinstance(data.get("server", {}), dict):
            raise ValueError
        key = auth.get("api_key")
        if key is not None and not isinstance(key, str):
            raise ValueError
        return data
    except ValueError:
        raise ValueError("Cannot determine oMLX authentication from its settings; review them locally") from None


def _reference(profile, files):
    provider, separator, model = str(profile.get("opencode_model", "")).partition("/")
    route = dict(provider=provider, model=model, port=profile.get("port"))
    reference = profile.get("opencode_auth")
    if reference:
        if not isinstance(reference, dict) or any(reference.get(k) != route[k] for k in route):
            raise ValueError("Saved credential reference does not match the selected local route")
        return reference
    return local_providers.credential_reference(files, route) if separator else None


def _requirements(config, repo, home):
    selected = _selected(config) or []
    files = local_providers.config_files(home, repo)
    if len(files) > 128:
        raise ValueError("Too many local OpenCode sources for credential setup")
    routes = local_providers.read(files, compatible_only=True)
    profiles = []
    for engine in _NAMES:
        known = [p for p in selected if p["engine"] == engine]
        if not known:
            known = [dict(engine=engine, port=r["port"],
                          opencode_model=r["provider"] + "/" + r["model"])
                     for r in routes if r.get("engine") == engine]
        # Presence and activity are evidence for endpoints, never prerequisites
        # for asking the user's authentication preference for a supported engine.
        profiles.extend(known or [dict(engine=engine)])
    required = []
    for profile in profiles:
        engine = profile["engine"]
        if "auth_default" in profile:
            import credential_probe
            if profile["auth_default"] != credential_probe.DEFAULTS[engine]:
                raise ValueError("The selected public authentication default is unsupported")
        name = _name(profile.get("key_env") or _NAMES[engine])
        reference = _reference(profile, files)
        names, value, source = [], None, None
        settings = _omlx_settings(profile, home) if engine == "omlx" else {}
        port = profile.get("port", settings.get("server", {}).get("port", 8888 if engine == "unsloth" else 8000))
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Select a valid local service port before preparing its credentials")
        if reference:
            try:
                names = list(dict.fromkeys(_name(n) for n in local_providers.credential_variables(reference)))
                if not names:
                    value = local_providers.resolve_credential(reference)
                    source = "OpenCode provider or credential file"
            except (ValueError, OSError, TypeError, KeyError):
                raise ValueError("Cannot resolve the selected OpenCode credential; repair its reference locally") from None
        elif engine == "omlx":
            value = settings.get("auth", {}).get("api_key") or None
            source = "oMLX settings" if value else None
        # Show oMLX's documented public fallback even when no key is configured,
        # so the user can explicitly choose between default and personal auth.
        for variable in names or [name]:
            item = dict(name=variable, engine=engine, port=port, value=value, source=source,
                        profile=profile, reference=reference)
            if any(old["name"] == variable and old["value"] is not None and value is not None
                   and old["value"] != value for old in required):
                raise ValueError("Different selected credentials use the same variable; assign distinct names locally")
            if not any((old["name"], old["engine"], old["port"]) == (variable, engine, port) for old in required):
                required.append(item)
    return required


def read_defaults(config):
    """Return public choices and verification status, never credential values."""
    import credential_probe
    path = Path(config).expanduser().absolute().with_suffix(".credentials.json")
    if not path.exists():
        return []
    try:
        if path.is_symlink():
            raise ValueError
        data = _json(path)
        if set(data) != {"schema", "defaults"} or data["schema"] != "smoa-credential-defaults-v1":
            raise ValueError
        rows = data["defaults"]
        if not isinstance(rows, list) or len(rows) > 128:
            raise ValueError
        for row in rows:
            if (not isinstance(row, dict) or set(row) != {"engine", "port", "default", "state"}
                    or row["engine"] not in _NAMES or type(row["port"]) is not int
                    or not 1024 <= row["port"] <= 65535 or row["state"] not in {"verified", "unverified"}
                    or row["default"] != credential_probe.DEFAULTS[row["engine"]]):
                raise ValueError
        if len({(row["engine"], row["port"]) for row in rows}) != len(rows):
            raise ValueError
        return rows
    except (ValueError, TypeError, KeyError):
        raise ValueError("The public credential choices file is invalid; review it locally") from None


def _write_defaults(config, rows):
    import tempfile
    path = Path(config).expanduser().absolute().with_suffix(".credentials.json")
    if path.is_symlink():
        raise ValueError("Public credential choices must use a direct regular-file path")
    if path.exists():
        read_defaults(config)  # Do not replace unrelated files.
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".smoa-credentials-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"schema": "smoa-credential-defaults-v1", "defaults": rows}, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _answer():
    try:
        return input().strip().casefold()
    except EOFError:
        return ""


def _verify_default(engine, port, public, defaults):
    import credential_probe
    result = credential_probe.probe(engine, port, public)
    state = result.get("state") if isinstance(result, dict) else None
    if state not in ("verified", "offline", "rejected", "unsupported_response"):
        state = "unverified"
    recorded = "verified" if state == "verified" else "unverified"
    row = dict(engine=engine, port=port, default=public, state=recorded)
    previous = next((index for index, old in enumerate(defaults)
                     if old["engine"] == engine and old["port"] == port), None)
    if previous is None:
        defaults.append(row)
    else:
        defaults[previous] = row
    if state == "verified":
        print("Documented default verified with read-only requests; no inference was run.", file=sys.stderr)
    elif state == "offline":
        print("Service offline: this public default remains unverified and will be checked when available.",
              file=sys.stderr)
    else:
        reason = {"rejected": "API access rejected",
                  "unsupported_response": "API response not recognized",
                  "unverified": "API access not verified"}[state]
        print(f"{reason} for {_LABELS[engine]} on local port {port}. "
              "Public preference saved as unverified; this does not block the remaining services.", file=sys.stderr)
        if state == "rejected" and engine == "unsloth":
            print("Unsloth requires Keyless API Access with full scope explicitly enabled on loopback, "
                  "or a personal API key with full access. Check this locally before use.", file=sys.stderr)
        else:
            print("Check the local service's port, version and authentication during assistant setup; "
                  "this result does not prove working API access.", file=sys.stderr)
    return state


def _ensure(item, defaults):
    import credential_probe
    name, engine, port = item["name"], item["engine"], item["port"]
    public = credential_probe.DEFAULTS[engine]
    saved = next((row for row in defaults if row["engine"] == engine and row["port"] == port), None)
    checked_default = None
    if saved is not None:
        print(f"Using saved default '{public}' for local port {port} ({saved['state']}).",
              file=sys.stderr)
        if saved["state"] == "verified":
            return
        checked_default = _verify_default(engine, port, public, defaults)
    elif any(row["engine"] == engine for row in defaults):
        # A remembered engine preference also applies when discovery later finds
        # its real port. Verification is endpoint-specific and must not transfer.
        print(f"Using this engine's saved default '{public}' for its new local port {port}; checking access.",
              file=sys.stderr)
        checked_default = _verify_default(engine, port, public, defaults)
    elif item["profile"].get("auth_default") == public:
        print(f"Using documented default '{public}' from the saved profile for local port {port}.", file=sys.stderr)
        checked_default = _verify_default(engine, port, public, defaults)
    if checked_default is not None and checked_default not in ("rejected", "unsupported_response"):
        return
    if checked_default is None and credential_store.read(name) is not None:
        print(f"Using a personal API key already in macOS Keychain for local port {port}; no new answer needed.",
              file=sys.stderr)
        return
    value, source = item["value"], item["source"]
    if value is None and os.environ.get(name):
        value, source = credential_store.resolve(name), "current environment"
    # A documented compatibility string is public metadata, never a secret to
    # save in Keychain. The user's choice is retained even while the server is off.
    if value == public:
        value, source = None, None
    default_choice = ("Use local oMLX without an API key (server default; client placeholder: omlx)"
                      if engine == "omlx" else
                      "Use keyless access (client placeholder: not-needed; full scope must be enabled)")
    print(f"{_LABELS[engine]}: choose authentication for local port {port} (the service may be offline).\n"
          f"  1) {default_choice}\n"
          "  2) Enter a personal API key (hidden; saved in macOS Keychain)", file=sys.stderr)
    print("     " + credential_probe.CONDITIONS[engine], file=sys.stderr)
    print("     Source: " + credential_probe.SOURCES[engine], file=sys.stderr)
    if engine == "unsloth":
        print("     Personal keys: Settings > API, full access; inference-only keys cannot load models.",
              file=sys.stderr)
    if value is not None:
        print("  3) Save the existing credential from " + source + " in macOS Keychain", file=sys.stderr)
    print("Choose 1, 2" + (" or 3" if value is not None else "") + " (Enter cancels) > ",
          end="", file=sys.stderr, flush=True)
    answer = _answer()
    if answer == "1":
        if checked_default is None:
            _verify_default(engine, port, public, defaults)
    elif answer == "2":
        if not credential_store.prompt(name):
            raise ValueError("A required API key was not saved; rerun credential setup in the terminal")
    elif answer == "3" and value is not None:
        credential_store.write(name, value)
        print(f"Saved {name} in macOS Keychain. Its original source still contains the original value.",
              file=sys.stderr)
        if source == "OpenCode provider or credential file":
            print(f"To use Keychain through SMoA, replace that provider's apiKey locally with {{env:{name}}}. "
                  "No source file was modified.", file=sys.stderr)
    else:
        raise ValueError("Credential setup cancelled; no model service was started or stopped")
    if answer in ("2", "3"):
        # Default preferences follow an engine to newly discovered ports, so
        # switching to personal authentication must clear that preference too.
        defaults[:] = [row for row in defaults if row["engine"] != engine]
        if item["profile"].get("auth_default") == public:
            print(f"The saved profile still selects keyless authentication. Ask the setup assistant to "
                  f"replace its auth_default with the key_env reference {name}; the configuration was not changed.",
                  file=sys.stderr)


def main(args):
    if sys.platform != "darwin":
        raise ValueError("Secure credential setup requires the native macOS Keychain")
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Configure API keys in an interactive terminal, never in chat")
    name = getattr(args, "set_name", None)
    if name is not None:
        if not credential_store.prompt(_name(name)):
            raise ValueError("No API key was saved; existing Keychain entry is unchanged")
        return 0
    config = Path(getattr(args, "config", None) or Path.home() / ".config/smoa/mac.json").expanduser().absolute()
    repo = Path(getattr(args, "repo", None) or Path.cwd()).expanduser().absolute()
    defaults = read_defaults(config)
    before = list(defaults)
    requirements = _requirements(config, repo, Path.home())
    print("Authentication is configured separately for each supported engine, including those not installed or running.\n"
          "Menus appear one at a time; existing choices are shown and reused.\n"
          "DwarfStar: no personal API key required (public client placeholder: dsv4-local).\n"
          "DFlash: no separate API key; it uses its hosting service's authentication.\n"
          "Splash through oMLX: internal authentication is managed by oMLX; no separate key is requested.",
          file=sys.stderr)
    for index, engine in enumerate(_NAMES, 1):
        print(f"\n{index}/{len(_NAMES)} — {_LABELS[engine]}", file=sys.stderr)
        for requirement in requirements:
            if requirement["engine"] != engine:
                continue
            _ensure(requirement, defaults)
            if defaults != before:
                _write_defaults(config, defaults)
                before = list(defaults)
    print("Credential setup complete. Personal keys stay in Keychain; public defaults and verification status are recorded separately.",
          file=sys.stderr)
    return 0
