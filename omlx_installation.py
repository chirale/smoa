"""Inspect known oMLX installations without launching a shell or the macOS app."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import stat


_TEXT_LIMIT = 8192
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
    # Swift's shellQuote always uses single quotes, including this escape for
    # apostrophes. Requiring that exact expression excludes shell expansion,
    # substitutions, operators, redirections and added command arguments.
    quoted = "'" + words[1].replace("'", "'\"'\"'") + "'"
    if lines[-1] != f'exec {quoted} "$@"':
        return None
    return target


def inspect_cli(path, home) -> dict:
    """Validate file metadata and the app shim's static target without execution.

    ``cli`` preserves the supplied executable path when valid. In particular,
    the app shim retains its bootstrap behavior. ``mounted_volume`` also checks
    resolved paths and shim targets, so a valid but mounted app is identifiable.
    Failure reasons are fixed identifiers and never contain file contents.
    """
    result = {"available": False, "cli": None, "mounted_volume": False, "reason": None}

    def fail(reason):
        result["reason"] = reason
        return result

    try:
        candidate = Path(path).absolute()
        app_shim = Path(home).absolute() / ".omlx/bin/omlx"
        result["mounted_volume"] = _mounted(candidate)
        if candidate.suffix.casefold() == ".dmg":
            return fail("disk_image")
        if _gui(candidate):
            return fail("app_gui")
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            return fail("missing")
        result["mounted_volume"] |= _mounted(resolved)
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
        if is_shim and not (candidate.is_symlink() and _app_cli(resolved)):
            target = _shim_target(candidate)
            if target is None:
                return fail("unresolved_app_shim")
            result["mounted_volume"] |= _mounted(target)
            try:
                target_resolved = target.resolve(strict=True)
                result["mounted_volume"] |= _mounted(target_resolved)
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
    home = Path(home).absolute()
    candidates = [home / ".omlx/bin/omlx", _SYSTEM_APPLICATIONS / _APP_CLI,
                  home / "Applications" / _APP_CLI]
    result = []
    for candidate in candidates:
        found = inspect_cli(candidate, home)
        if found["available"] and found["cli"] not in result:
            result.append(found["cli"])
    return result
