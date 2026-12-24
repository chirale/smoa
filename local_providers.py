"""Inventario statico dei provider OpenCode. Nessun comando, rete o espansione."""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

_EOL = re.compile(r"[\r\n]")


def config_files(home: Path, repo: Path) -> list[Path]:
    """Ordine di sovrapposizione dei soli file JSON/JSONC locali presenti."""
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
        # Percorso relativo alla directory del progetto, mai valutato dalla shell.
        add(repo / explicit)
    ancestors = [*reversed(repo.parents), repo]
    for folder in ancestors:
        directory(folder)
    for folder in ancestors:
        directory(folder / ".opencode")
    # I file amministrati di macOS hanno priorità anche sul progetto.
    directory(Path("/Library/Application Support/opencode"))
    return found


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Chiave duplicata")
        result[key] = value
    return result


def _jsonc(path):
    if not path.is_file():
        raise ValueError("Configurazione non disponibile")
    limit = 4 * 1024 * 1024
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Configurazione troppo grande")
    text = raw.decode("utf-8-sig")
    # Conserva le stringhe letterali (incluse sequenze come //, /* o ,}).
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
                        raise ValueError("Virgola inattesa")
            parts.append(text[pos])
            pos += 1
    obj = json.loads("".join(parts), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError("Struttura inattesa")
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
    # Nessun URL, template, comando, path assoluto o token con prefisso noto.
    return (isinstance(value, str) and len(value) <= 512
            and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_./:+-]*", value)
            and "//" not in value and ".." not in value
            and not re.search(r"(?:^|/)(?:sk-|hf_|gh[pousr]_|github_pat_|xox[baprs]-)", value, re.I))


def _entry(raw, version, compatible_only=False):
    """Proietta subito ogni sorgente sui soli campi utili al confronto."""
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
    return result


def read(files: list[Path], compatible_only=False) -> list[dict]:
    """Restituisce candidati, mai credenziali o impostazioni di lancio.

    Un file illeggibile potrebbe invalidare un endpoint precedente. Si scarta
    l'inventario ambiguo senza stampare il testo della configurazione.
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
                current.update(_entry(raw, version, compatible_only))
                if "name" in raw:
                    current["engine"] = _engine(name, raw["name"])
                for model, spec in raw.get("models", {}).items():
                    current["models"].setdefault(model, {}).update(_entry(spec, version, compatible_only))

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
                result.append(dict(provider=name, port=port, model=model,
                                   server_id=server_id, engine=provider["engine"]))
    return sorted(result, key=lambda row: (row["provider"], row["model"]))
