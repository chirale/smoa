"""Versioned diagnostic combinations containing only fixed issue flags.

Codes are not exit statuses or hashes. Never reorder or reuse a version-1 bit.
Code zero means no detected issues; otherwise the decimal code is BASE + the
bitwise union of flags. Neither local paths nor credentials enter the encoding.
"""
from __future__ import annotations

import re


VERSION = 1
BASE = 1_000_000_000
# Each row is (stable key, description, suggested action). Position is the bit.
_ROWS = (
    ("repository_missing", "Git repository is not configured", "Select an existing Git project with --repo."),
    ("checks_missing", "Project check command is not configured", "Specify the project's test command with --check."),
    ("opencode_missing", "OpenCode executable was not found", "Make OpenCode available on PATH or specify --bin opencode=PATH."),
    ("unsloth_missing", "Unsloth executable was not found", "Check the active environment or specify --bin unsloth=PATH."),
    ("omlx_missing", "oMLX executable was not found", "Check the active environment or specify --bin omlx=PATH."),
    ("dwarfstar_missing", "DwarfStar executable was not found", "Check the active environment or specify --bin dwarfstar=PATH."),
    ("weights_missing", "No matching complete model weights were found", "Add the model directory with --models or bind weights with --select."),
    ("weights_ambiguous", "Multiple model weight variants match", "Choose a numbered variant during discovery or use --select."),
    ("route_missing", "A matching local OpenCode route was not found", "Configure the local OpenCode provider/model route."),
    ("route_ambiguous", "Multiple local OpenCode routes match", "Choose a numbered route during discovery or use --route."),
    ("pair_unconfirmed", "The model weights and route need confirmation", "Confirm that their identifiers refer to the same model variant."),
    ("env_missing", "A required environment variable is unavailable", "Set the declared variable or configure a reusable OpenCode apiKey."),
    ("credential_unavailable", "The OpenCode credential could not be resolved", "Check apiKey and its environment or file reference in OpenCode."),
    ("history_missing", "Authorized history files were not found", "Save pending shell history or specify --history PATH."),
    ("history_unrecognized", "No supported launches were recognized in history", "Save pending history and check the supported launch forms."),
    ("placeholders", "The selected configuration still contains placeholders", "Rerun prepare-setup with the missing model and route bindings."),
    ("config_missing", "The selected configuration file is missing", "Run discovery or select an existing configuration file."),
    ("config_invalid", "The configuration is invalid", "Check the configuration format and the detailed local error message."),
    ("unsupported_host", "The host does not support real inference", "Use a native Apple Silicon macOS environment for real inference."),
    ("port_in_use", "A configured service port is already in use", "Stop the existing inference server before retrying."),
    ("runtime_failure", "A runtime operation failed", "Inspect the local error details; this flag does not identify a specific runtime cause."),
    ("calibration_failed", "Calibration did not pass for every profile", "Inspect the local calibration report before running a task."),
    ("unsloth_affected", "An Unsloth profile is affected", "Use this context with the other reported issue flags."),
    ("omlx_affected", "An oMLX profile is affected", "Use this context with the other reported issue flags."),
    ("dwarfstar_affected", "A DwarfStar profile is affected", "Use this context with the other reported issue flags."),
)
FLAGS = {key: 1 << bit for bit, (key, _, _) in enumerate(_ROWS)}
DESCRIPTIONS = {key: description for key, description, _ in _ROWS}
ACTIONS = {key: action for key, _, action in _ROWS}
KNOWN_MASK = sum(FLAGS.values())


def encode(issues) -> int:
    """Encode a set of fixed keys, independent of order and duplicate entries."""
    if isinstance(issues, (str, bytes)):
        raise ValueError("Diagnostic issues must be an iterable of fixed issue keys")
    try:
        iterator = iter(issues)
    except TypeError:
        raise ValueError("Diagnostic issues must be an iterable of fixed issue keys") from None
    mask = 0
    for key in iterator:
        if not isinstance(key, str) or key not in FLAGS:
            raise ValueError("Unknown diagnostic issue")
        mask |= FLAGS[key]
    return VERSION * BASE + mask if mask else 0


def decode(code: int | str) -> list[str]:
    """Decode only canonical supported codes; never guess unknown flags."""
    if isinstance(code, str):
        if not re.fullmatch(r"0|[1-9][0-9]{0,9}", code):
            raise ValueError("Use a decimal diagnostic number without signs or separators")
        code = int(code)
    if type(code) is not int or code < 0:
        raise ValueError("Use a nonnegative integer diagnostic number")
    if code == 0:
        return []
    version, mask = divmod(code, BASE)
    if version != VERSION:
        raise ValueError("Unsupported diagnostic code version; use a matching SMoA version")
    if not mask or mask & ~KNOWN_MASK:
        raise ValueError("Unknown diagnostic flags or noncanonical empty code")
    return [key for key, flag in FLAGS.items() if mask & flag]


def format_code(issues) -> str:
    return f"SMoA diagnostic code: {encode(issues)} (share only this number)"


def format_report(issues) -> str:
    """Keep local paths, command arguments and credential values out of the report."""
    code = encode(issues)
    text = format_code(decode(code))
    if code:
        text += f"\nReview suggested actions with: smoa decode {code}"
    return text


def _failure(error, message, issues):
    error.code = encode(issues)
    error.issues = tuple(decode(error.code))
    return f"{message}\n{format_report(error.issues)}"


class DiagnosticError(ValueError):
    """A detailed local failure paired with a non-sensitive diagnostic number."""

    def __init__(self, message: str, issues):
        super().__init__(_failure(self, message, issues))


class DiagnosticRuntimeError(RuntimeError):
    """A runtime failure retaining the original RuntimeError boundary."""

    def __init__(self, message: str, issues):
        super().__init__(_failure(self, message, issues))


def add_command(modes):
    parser = modes.add_parser("decode", help="Decode a SMoA diagnostic number without reading local configuration")
    parser.add_argument("code", help="Decimal diagnostic number printed by SMoA")


def main(args):
    issues = decode(args.code)
    print(format_code(issues))
    if not issues:
        print("No issues were detected by the checks that produced this code.")
        return
    print("Flag | Problem | Suggested action")
    for key in issues:
        print(f"{FLAGS[key]} | {DESCRIPTIONS[key]} | {ACTIONS[key]}")
