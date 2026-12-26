"""Inspect known oMLX installations without launching a shell or the macOS app."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import stat


_TEXT_LIMIT = 8192
_LINK_LIMIT = 32
_SYSTEM_APPLICATIONS = Path("/Applications")
_APP_CLI = Path("oMLX.app/Contents/MacOS/omlx-cli")
_SHIM_PREFIX = [
    "#!/bin/sh",
    'BOOTSTRAP="$HOME/Library/Application Support/oMLX/base-path"',
    'if [ -r "$BOOTSTRAP" ]; then',
    'IFS= read -r OMLX_BASE_PATH < "$BOOTSTRAP" || OMLX_BASE_PATH=""',
    'if [ -n "$OMLX_BASE_PATH" ]; then',
    "export OMLX_BASE_PATH",
    "fi",
    "fi",
]


def _text(path):
    """Read small regular files only; never source their contents."""
    try:
        info = path.stat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= _TEXT_LIMIT:
            with path.open("rb") as stream:
                data = stream.read(_TEXT_LIMIT + 1)
            if len(data) <= _TEXT_LIMIT:
                return data.decode("utf-8")
    except (OSError, UnicodeError, ValueError):
        pass
    return ""


def _literal_absolute(raw):
    if (not isinstance(raw, str) or not raw
            or any(ord(char) < 32 or ord(char) == 127 for char in raw)
            or "$" in raw or "`" in raw):
        return None
    try:
        path = Path(raw)
        return path if path.is_absolute() else None
    except (OSError, ValueError):
        return None


def base_path(home) -> Path:
    """Return the app's literal bootstrap directory, or its default directory.

    The selected directory need not exist before the first server start. Shell
    expressions and relative paths are never expanded or interpreted.
    """
    home = Path(home).absolute()
    raw = _text(home / "Library/Application Support/oMLX/base-path").strip()
    return _literal_absolute(raw) or home / ".omlx"


def _mounted(path):
    raw = str(path).replace("\\", "/")
    return raw == "/Volumes" or raw.startswith("/Volumes/")


def _mount_point(path):
    raw = str(path).replace("\\", "/")
    if raw.startswith("/Volumes/") and len(raw.split("/")) >= 3:
        return "/Volumes/" + raw.split("/")[2]
    return "/Volumes" if raw == "/Volumes" else None


def _resolved_target(path):
    """Follow bounded literal links, retaining missing mounted-volume targets."""
    current, visited = path, set()
    for _ in range(_LINK_LIMIT):
        if current in visited:
            raise RuntimeError("Symlink cycle")
        visited.add(current)
        if current.is_symlink():
            target = current.readlink()
            current = target if target.is_absolute() else current.parent / target
            continue
        # strict=False also resolves symlinks in parent directories when the
        # final target is missing. It never mounts a volume or executes a file.
        resolved = current.resolve(strict=False)
        if resolved == current:
            return resolved
        current = resolved
    raise RuntimeError("Symlink chain limit")


def _gui(path):
    return (path.name.casefold() == "omlx"
            and path.parent.name.casefold() == "macos"
            and path.parent.parent.name.casefold() == "contents"
            and path.parent.parent.parent.suffix.casefold() == ".app")


def _app_cli(path):
    return (path.name == "omlx-cli" and path.parent.name == "MacOS"
            and path.parent.parent.name == "Contents"
            and path.parent.parent.parent.suffix.casefold() == ".app")


def _shim_target(path):
    # Accept only the official app template or its simple literal forwarding
    # form. Merely finding an exec line in an arbitrary script is insufficient:
    # that script might execute other commands before forwarding to the CLI.
    lines = [line.strip() for line in _text(path).splitlines() if line.strip()]
    if len(lines) < 2 or lines[:-1] not in (_SHIM_PREFIX, ["#!/bin/sh"]):
        return None
    try:
        words = shlex.split(lines[-1], posix=True)
    except ValueError:
        return None
    if len(words) != 3 or words[0] != "exec" or words[2] != "$@":
        return None
    target = _literal_absolute(words[1])
    if target is None or not _app_cli(target):
        return None
    # Accept only equivalent literal quoting forms, not arbitrary shell syntax.
    # The target already excludes substitutions and expansion characters.
    single = "'" + words[1].replace("'", "'\"'\"'") + "'"
    double = '"' + words[1].replace("\\", "\\\\").replace('"', '\\"') + '"'
    literals = {single, double, shlex.quote(words[1])}
    if lines[-1] not in {f'exec {quoted} "$@"' for quoted in literals}:
        return None
    return target


def inspect_cli(path, home) -> dict:
    """Validate file metadata and the app shim's static target without execution.

    ``cli`` preserves the supplied executable path when valid. In particular,
    the app shim retains its bootstrap behavior. ``mounted_volume`` also checks
    resolved paths and shim targets, so a valid but mounted app is identifiable.
    Failure reasons are fixed identifiers and never contain file contents.
    """
    result = {"available": False, "cli": None, "mounted_volume": False, "reason": None,
              "command_path": None, "command_exists": False, "target_path": None,
              "target_exists": False, "mount_point": None}

    def fail(reason):
        result["reason"] = reason
        return result

    def target_evidence(target):
        result["target_path"] = str(target)
        result["target_exists"] = target.exists()
        result["mounted_volume"] |= _mounted(target)
        result["mount_point"] = _mount_point(target) or result["mount_point"]

    try:
        candidate = Path(path).absolute()
        app_shim = Path(home).absolute() / ".omlx/bin/omlx"
        result["command_path"] = str(candidate)
        result["command_exists"] = os.path.lexists(candidate)
        result["mounted_volume"] = _mounted(candidate)
        result["mount_point"] = _mount_point(candidate)
        target_evidence(candidate)
        if candidate.suffix.casefold() == ".dmg":
            return fail("disk_image")
        if _gui(candidate):
            return fail("app_gui")
        try:
            resolved = _resolved_target(candidate)
        except (OSError, RuntimeError):
            return fail("missing")
        target_evidence(resolved)
        if not result["target_exists"]:
            return fail("missing_mount_target" if result["mounted_volume"] else "missing")
        if resolved.suffix.casefold() == ".dmg":
            return fail("disk_image")
        if _gui(resolved):
            return fail("app_gui")
        if not stat.S_ISREG(resolved.stat().st_mode):
            return fail("not_regular_file")
        if not os.access(candidate, os.X_OK):
            return fail("not_executable")
        # A symlink directly to the bundled CLI already proves target presence.
        # Aliases to a regular shim still need its embedded target checked.
        # A broken shim must not prevent a separate PATH CLI from being used.
        is_shim = candidate == app_shim
        if not is_shim and not app_shim.is_symlink():
            try:
                is_shim = resolved == app_shim.resolve(strict=True)
            except (OSError, RuntimeError):
                pass
        target = _shim_target(candidate)
        # Literal app forwarders can be placed anywhere on PATH. An untrusted
        # script mentioning the app CLI still needs full-template recognition.
        app_forwarder = target is not None or "omlx-cli" in _text(candidate)
        if (is_shim or app_forwarder) and not (candidate.is_symlink() and _app_cli(resolved)):
            if target is None:
                return fail("unresolved_app_shim")
            target_evidence(target)
            try:
                target_resolved = _resolved_target(target)
                target_evidence(target_resolved)
                if not result["target_exists"]:
                    return fail("missing_mount_target" if result["mounted_volume"] else "missing_app_cli")
                if (_gui(target_resolved) or target_resolved.suffix.casefold() == ".dmg"
                        or not stat.S_ISREG(target_resolved.stat().st_mode)
                        or not os.access(target, os.X_OK)):
                    return fail("invalid_app_cli")
            except (OSError, RuntimeError):
                return fail("missing_app_cli")
        result.update(available=True, cli=str(candidate))
        return result
    except (OSError, RuntimeError, TypeError, ValueError):
        return fail("invalid_path")


def cli_candidates(home) -> list[str]:
    """Return available known CLI locations, without scanning or mounting DMGs."""
    return [found["cli"] for found in cli_inventory(home) if found["available"]]


def cli_inventory(home, paths=()) -> list[dict]:
    """Include unavailable known/PATH candidates so stale mounts stay visible."""
    home = Path(home).absolute()
    candidates = [home / ".omlx/bin/omlx", _SYSTEM_APPLICATIONS / _APP_CLI,
                  home / "Applications" / _APP_CLI, *paths]
    result, seen = [], set()
    for candidate in candidates:
        found = inspect_cli(candidate, home)
        key = found["command_path"]
        if key not in seen:
            result.append(found)
            seen.add(key)
    return result
