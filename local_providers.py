"""Local OpenCode inventory and on-demand credentials. No commands or networking."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import credential_store

_EOL = re.compile(r"[\r\n]")


def config_files(home: Path, repo: Path) -> list[Path]:
    """Precedence order of existing local JSON/JSONC files only."""
    home, repo = home.absolute(), repo.absolute()
    found = []

    def add(path):
        if path.is_file() and path not in found:
            found.append(path)

    def directory(folder):
        for name in ("opencode.json", "opencode.jsonc"):
            add(folder / name)

    xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    directory((xdg if xdg.is_absolute() else home / ".config") / "opencode")
    if explicit := os.environ.get("OPENCODE_CONFIG"):
        # Path relative to the project directory, never evaluated by a shell.
        add(repo / explicit)
    ancestors = [*reversed(repo.parents), repo]
    for folder in ancestors:
        directory(folder)
    for folder in ancestors:
        directory(folder / ".opencode")
    # Managed macOS files take precedence over project files as well.
    directory(Path("/Library/Application Support/opencode"))
    return found


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def credential_environment(reference: dict, *, default=None) -> dict:
    """Environment substitutions for the selected local route's client only."""
    resolve_credential(reference, default=default)
    row = _credential_row([Path(path) for path in reference["files"]], reference)
    value, _ = row["_credential"]
    return {match[2]: default or credential_store.resolve(match[2])
            for match in _SUBSTITUTION.finditer(value) if match[1] == "env"}


def credential_variables(reference: dict) -> list[str]:
    """Names only, without retrieving a secret or requiring it to exist yet."""
    if credential_reference([Path(path) for path in reference["files"]], reference) != reference:
        raise ValueError("Invalid OpenCode credential reference")
    row = _credential_row([Path(path) for path in reference["files"]], reference)
    value, _ = row["_credential"]
    return sorted({match[2] for match in _SUBSTITUTION.finditer(value) if match[1] == "env"})


def _jsonc(path):
    if not path.is_file():
        raise ValueError("Configuration is unavailable")
    limit = 4 * 1024 * 1024
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Configuration is too large")
    text = raw.decode("utf-8-sig")
    # Preserve string literals (including sequences such as //, /* or ,}).
    parts = []
    pos = 0
    while pos < len(text):
        if text[pos] == '"':
            _, end = json.decoder.scanstring(text, pos + 1)
            parts.append(text[pos:end])
            pos = end
        elif text.startswith("//", pos):
            end = _EOL.search(text, pos)
            pos = len(text) if end is None else end.start()
            parts.append(" ")
        elif text.startswith("/*", pos):
            pos = text.index("*/", pos + 2) + 2
            parts.append(" ")
        else:
            if text[pos] in "}]":
                while parts and parts[-1].isspace():
                    parts.pop()
                if parts and parts[-1] == ",":
                    parts.pop()
                    while parts and parts[-1].isspace():
                        parts.pop()
                    if not parts or parts[-1] in ("[", "{", ","):
                        raise ValueError("Unexpected comma")
            parts.append(text[pos])
            pos += 1
    obj = json.loads("".join(parts), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError("Unexpected structure")
    return obj


def _port(url, compatible_only=False):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\x7f?#@$%{}\\]", url):
        return None
    try:
        split = urlsplit(url)
        if split.scheme not in ("http", "https") or not split.hostname or not split.port:
            return None
        host = f"[{split.hostname}]" if ":" in split.hostname else split.hostname
        if split.netloc.lower() != f"{host}:{split.port}":
            return None
        if compatible_only and (split.scheme!="http" or split.port<1024 or
                                split.hostname not in ("127.0.0.1","localhost") or
                                split.path.rstrip("/") not in ("", "/v1")):
            return None
        if split.hostname != "localhost" and not ipaddress.ip_address(split.hostname).is_loopback:
            return None
        return split.port
    except ValueError:
        return None


def _engine(provider, name):
    label = provider + " " + (name if isinstance(name, str) else "")
    tests = {"omlx": "omlx", "unsloth": "unsloth", "dwarfstar": r"dwarf[ _-]*star|ds4"}
    engines = [key for key, pat in tests.items() if re.search(pat, label, re.I)]
    return engines[0] if len(engines) == 1 else None


def _identifier(value):
    # No URLs, templates, commands, absolute paths or tokens with known prefixes.
    return (isinstance(value, str) and len(value) <= 512
            and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./:+-]*", value)
            and "//" not in value and ".." not in value
            and not re.search(r"(?:^|/)(?:sk-|hf_|gh[pousr]_|github_pat_|xox[baprs]-)", value, re.I))


def _entry(raw, version, compatible_only=False, credential_path=None):
    """Immediately reduce each source to the fields needed for matching."""
    if not isinstance(raw, dict):
        return {"disabled": True}
    result = {k: raw[k] for k in ("disabled", "type", "enabled") if k in raw}
    key = "id" if version == "provider" else "modelID"
    if key in raw:
        result["server_id"] = raw[key]
    options = raw.get("options" if version == "provider" else "settings", {})
    if not isinstance(options, dict) or "endpoint" in options:
        result["port"] = None
    elif "baseURL" in options:
        result["port"] = _port(options["baseURL"], compatible_only)
    if credential_path is not None and isinstance(options, dict) and "apiKey" in options:
        # Private, short-lived data only. Public inventory never includes it.
        result["_credential"] = (options["apiKey"], credential_path)
    return result


def _read(files: list[Path], compatible_only=False, credentials=False) -> list[dict]:
    """Merge bounded config data; credentials remain private to this module.

    An unreadable file could invalidate a previous endpoint. Discard the
    ambiguous inventory without printing the configuration text.
    """
    providers = {}
    allowed, denied = None, set()
    for path in files:
        try:
            cfg = _jsonc(path)
        except (OSError, ValueError, RecursionError):
            return []
        for field in ("enabled_providers", "disabled_providers"):
            if field in cfg:
                names = cfg[field]
                if not isinstance(names, list) or not all(isinstance(s, str) for s in names):
                    return []
                if field == "enabled_providers":
                    allowed = set(names)
                else:
                    denied = set(names)
        for version in ("provider", "providers"):
            items = cfg.get(version, {})
            if not isinstance(items, dict):
                return []
            for name, raw in items.items():
                if not _identifier(name) or "/" in name:
                    continue
                if not isinstance(raw, dict) or not isinstance(raw.get("models", {}), dict):
                    providers.pop(name, None)
                    continue
                if providers.get(name, {}).get("version") != version:
                    providers[name] = {"version": version, "models": {}, "engine": _engine(name, None)}
                current = providers[name]
                credential_path = path if credentials else None
                current.update(_entry(raw, version, compatible_only, credential_path))
                if "name" in raw:
                    current["engine"] = _engine(name, raw["name"])
                for model, spec in raw.get("models", {}).items():
                    current["models"].setdefault(model, {}).update(
                        _entry(spec, version, compatible_only, credential_path))

    result = []
    for name, provider in providers.items():
        if name in denied or (allowed is not None and name not in allowed):
            continue
        if provider.get("disabled") or provider.get("enabled") is False or not provider.get("port"):
            continue
        for model, spec in provider["models"].items():
            server_id = spec.get("server_id", model)
            if (not _identifier(model) or not _identifier(server_id)
                    or spec.get("disabled") or spec.get("enabled") is False
                    or spec.get("type", "chat") != "chat"):
                continue
            port = spec.get("port", provider["port"])
            if port:
                row = dict(provider=name, port=port, model=model,
                           server_id=server_id, engine=provider["engine"])
                if credentials:
                    row["_credential"] = spec.get("_credential", provider.get("_credential"))
                result.append(row)
    return sorted(result, key=lambda row: (row["provider"], row["model"]))


def read(files: list[Path], compatible_only=False) -> list[dict]:
    """Return candidates only, without expanding or exposing credentials."""
    return _read(files, compatible_only)


_SUBSTITUTION = re.compile(r"\{(env|file):([^{}]+)\}")
_CREDENTIAL_LIMIT = 8192


def _supported_credential(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > _CREDENTIAL_LIMIT
            or re.search(r"[\x00-\x1f\x7f]", value)):
        return False
    for match in _SUBSTITUTION.finditer(value):
        kind, target = match.groups()
        if kind == "env" and not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", target):
            return False
        if kind == "file" and not target.strip():
            return False
    return not re.search(r"[{}]", _SUBSTITUTION.sub("", value))


def _credential_row(files, route):
    return next((row for row in _read(files, compatible_only=True, credentials=True)
                 if all(row.get(key) == route.get(key) for key in ("provider", "model", "port"))), None)


def credential_reference(files: list[Path], route: dict) -> dict | None:
    """Persist only where to reread a key, never the key or its expression."""
    paths = [Path(path).absolute() for path in files]
    row = _credential_row(paths, route)
    if row is None or row.get("_credential") is None:
        return None
    value, _ = row["_credential"]
    if not _supported_credential(value):
        return None
    return dict(files=[str(path) for path in paths], provider=row["provider"],
                model=row["model"], port=row["port"])


def resolve_credential(reference: dict, *, default=None) -> str:
    """Resolve in memory after confirming that the saved route is still local."""
    if (not isinstance(reference, dict) or not _identifier(reference.get("provider"))
            or "/" in reference["provider"] or not _identifier(reference.get("model"))
            or type(reference.get("port")) is not int or not 1024 <= reference["port"] <= 65535
            or not isinstance(reference.get("files"), list) or not reference["files"]
            or len(reference["files"]) > 128
            or not all(isinstance(path, str) and Path(path).is_absolute() for path in reference["files"])):
        raise ValueError("Invalid OpenCode credential reference")
    row = _credential_row([Path(path) for path in reference["files"]], reference)
    if row is None or row.get("_credential") is None:
        raise ValueError("OpenCode credential or matching local route is unavailable; repeat discovery")
    if default is not None:
        from credential_probe import DEFAULTS
        if default != DEFAULTS.get(row.get("engine")):
            raise ValueError("Invalid documented authentication default")
    value, source = row["_credential"]
    if not _supported_credential(value):
        raise ValueError("OpenCode apiKey is empty or uses an unsupported value")

    def substitute(match):
        kind, target = match.groups()
        if kind == "env":
            result = default or credential_store.resolve(target)
            if not result:
                raise ValueError("Credential unavailable; run smoa credentials in a terminal: " + target)
            return result
        try:
            path = Path(target).expanduser()
            if not path.is_absolute():
                path = source.parent / path
            if not path.is_file():
                raise ValueError("Missing credential file")
            with path.open("rb") as stream:
                raw = stream.read(_CREDENTIAL_LIMIT + 1)
            if len(raw) > _CREDENTIAL_LIMIT:
                raise ValueError("Oversized credential file")
            return raw.decode("utf-8").strip()
        except (OSError, ValueError, RuntimeError):
            raise ValueError("OpenCode credential file is unavailable or invalid") from None

    result = _SUBSTITUTION.sub(substitute, value)
    if default is not None and result != default:
        raise ValueError("OpenCode apiKey does not match the selected public default; use that placeholder or an environment reference")
    if (not result.strip() or len(result) > _CREDENTIAL_LIMIT or not result.isascii()
            or re.search(r"[\x00-\x1f\x7f]", result)):
        raise ValueError("OpenCode apiKey is empty or invalid")
    return result
