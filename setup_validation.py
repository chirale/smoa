"""Fresh static validation of local setup candidates without executing their commands."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import unicodedata

import diagnostics
import credential_probe
import discovery
import local_providers
import metal
import method
import model_inventory

_LIMIT = 8 * 1024 * 1024
_ENGINES = ("unsloth", "omlx", "dwarfstar")
_SECRET_FIELDS = {"apikey", "api_key", "token", "password", "authorization",
                  "access_token", "secret_key", "headers", "environment", "env"}
_SECRET_OPTIONS = {"--api-key", "--token", "--password", "--key", "--auth",
                   "--authorization", "--header", "--headers"}
_CLI_REASONS = {"disk_image", "app_gui", "missing", "missing_mount_target",
                "not_regular_file", "not_executable", "unresolved_app_shim",
                "missing_app_cli", "invalid_app_cli", "invalid_path"}
_PROVENANCE = {
    "architecture": {"general.architecture", "model_type", "architectures[0]"},
    "quantization.file_type": {"general.file_type"},
    "quantization.version": {"general.quantization_version"},
    "quantization.label": {"models.toml:quantizations.gguf_file_type"},
    "quantization.bits": {"quantization.bits", "quantization_config.bits"},
    "quantization.group_size": {"quantization.group_size", "quantization_config.group_size"},
    "quantization.method": {"quantization.mode", "quantization.quant_method",
                            "quantization_config.mode", "quantization_config.quant_method"},
}


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("Non-finite JSON value")


def _read(path):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
        raise ValueError("Expected a bounded regular JSON file")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_size > _LIMIT:
            raise ValueError("Expected a bounded regular JSON file")
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError("JSON size limit exceeded")
    return parse_object(raw)


def parse_object(raw):
    """Use the same strict JSON rules for validation and credential updates."""
    value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_constant=_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object")
    return value


def _text(value):
    return isinstance(value, str) and bool(value) and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def _absolute(value):
    return _text(value) and Path(value).is_absolute()


def _same_path(first, second):
    if not _absolute(first) or not _absolute(second):
        return False
    try:
        return Path(first).resolve() == Path(second).resolve()
    except (OSError, RuntimeError):
        return False


def _executable(value):
    if not _absolute(value):
        return False
    try:
        return stat.S_ISREG(Path(value).stat().st_mode) and os.access(value, os.X_OK)
    except (OSError, RuntimeError):
        return False


def _directory(value):
    if not _absolute(value):
        return False
    try:
        return Path(value).is_dir()
    except (OSError, RuntimeError):
        return False


def _mounted(value):
    if not _absolute(value):
        return False
    try:
        return (Path(value).is_relative_to(Path("/Volumes"))
                or Path(value).resolve().is_relative_to(Path("/Volumes")))
    except (OSError, RuntimeError):
        return False


def _has_secret_fields(value):
    if isinstance(value, dict):
        return any(key.casefold() in _SECRET_FIELDS or _has_secret_fields(child)
                   for key, child in value.items())
    if isinstance(value, list):
        return any(_has_secret_fields(child) for child in value)
    return False


def _option(argv, names):
    """Exactly one unambiguous literal value; never interpret shell syntax."""
    found = []
    for index, word in enumerate(argv):
        if word == "--":
            break
        name, sep, value = word.partition("=")
        if name not in names:
            continue
        if not sep:
            value = argv[index + 1] if index + 1 < len(argv) else ""
        found.append(value if value and not value.startswith("-") else None)
    return found[0] if len(found) == 1 else None


def _evidence_text(value, limit=256):
    if (not isinstance(value, str) or not 0 < len(value) <= limit
            or any(unicodedata.category(char).startswith("C") for char in value)):
        return None
    return value


def _evidence_path(value):
    value = _evidence_text(value, 4096)
    return value if value is not None and _absolute(value) else None


def _weight_evidence(row):
    """Keep bounded facts from a fresh scan, never arbitrary report fields."""
    if not isinstance(row, dict) or _evidence_path(row.get("path")) is None:
        return None
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    raw_quant = metadata.get("quantization")
    raw_quant = raw_quant if isinstance(raw_quant, dict) else {}
    quant = {}
    for key in ("label", "method"):
        value = _evidence_text(raw_quant.get(key), 128)
        if value is not None:
            quant[key] = value
    for key, lower, upper in (("bits", 1, 64), ("group_size", 1, 2**20),
                              ("file_type", 0, 2**32 - 1), ("version", 0, 2**32 - 1)):
        value = raw_quant.get(key)
        if type(value) is int and lower <= value <= upper:
            quant[key] = value
    provenance = metadata.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    status = metadata.get("status")
    size = row.get("bytes")
    return {"path": row["path"], "name": _evidence_text(row.get("name")),
            "format": row.get("format") if row.get("format") in ("gguf", "safetensors") else None,
            "bytes": size if type(size) is int and 0 <= size <= 2**63 - 1 else None,
            "complete": row.get("complete") if type(row.get("complete")) is bool else None,
            "metadata": {
                "architecture": _evidence_text(metadata.get("architecture")),
                "quantization": quant or None,
                "status": status if status in ("ok", "partial", "unknown", "unreadable") else "unknown",
                "source": _evidence_path(metadata.get("source")),
                "provenance": {key: provenance[key] for key, allowed in _PROVENANCE.items()
                               if isinstance(provenance.get(key), str) and provenance[key] in allowed},
            }}


def _auth_reference_shape(profile):
    """Validate declarations without resolving a secret or consulting Keychain."""
    name = profile.get("key_env")
    if name is not None and (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", name)):
        raise ValueError("Invalid credential variable declaration")
    default = profile.get("auth_default")
    if default is not None and default != credential_probe.DEFAULTS.get(profile.get("engine")):
        raise ValueError("Invalid public authentication default")
    reference = profile.get("opencode_auth")
    if reference is not None:
        if (not isinstance(reference, dict) or set(reference) != {"files", "provider", "model", "port"}
                or not isinstance(reference.get("files"), list) or not 1 <= len(reference["files"]) <= 128
                or not all(_absolute(path) for path in reference["files"])
                or type(reference.get("port")) is not int or reference["port"] != profile.get("port")
                or not _text(reference.get("provider")) or not _text(reference.get("model"))
                or "/" in reference["provider"]
                or f'{reference["provider"]}/{reference["model"]}' != profile.get("opencode_model")):
            raise ValueError("Invalid credential route binding")
        # This verifies the exact current reference and supported substitution
        # syntax, without opening credential files or resolving environment keys.
        local_providers.credential_variables(reference)
    return name is not None or default is not None or reference is not None


def _auth_only_report(report):
    """An incomplete discovery may defer only canonical authentication issues."""
    try:
        issues = report.get("issues")
        if (not isinstance(issues, list) or not issues
                or diagnostics.decode(report.get("diagnostic_code")) != issues
                or report.get("configured") is not False):
            return False
        allowed = {"env_missing", "credential_unavailable", *(engine + "_affected" for engine in _ENGINES)}
        if not set(issues) <= allowed or not set(issues) & {"env_missing", "credential_unavailable"}:
            return False
        if report.get("missing"):
            return False
        return all(isinstance(row, dict) and not row.get("missing")
                   and isinstance(row.get("issues"), list) and set(row["issues"]) <= allowed
                   for row in report.get("profiles", {}).values())
    except (ValueError, TypeError, AttributeError):
        return False


def load_and_validate(config_path: Path, report_path: Path, *, include_evidence=False, defer_auth=False):
    """Return parsed files and a secret-free static result, without side effects."""
    findings, warnings, issues, seen = [], [], set(), set()
    evidence_profiles, deferred_auth = {}, []

    def add(issue, field, action, index=None, engine=None):
        issues.add(issue)
        if engine in _ENGINES:
            issues.add(engine + "_affected")
        identity = (issue, field, index)
        if identity not in seen:
            finding = {"issue": issue, "field": field, "action": action}
            if index is not None:
                finding["profile"] = index  # Never echo an arbitrary profile alias.
            findings.append(finding)
            seen.add(identity)

    def finish(cfg, report):
        code = diagnostics.encode(issues)
        result = {"valid": not issues, "diagnostic_code": code,
            "issues": diagnostics.decode(code), "findings": findings, "warnings": warnings,
            "runtime_verified": False,
            "needs_user_input": bool(issues & {"repository_missing", "checks_missing", "weights_missing",
                                                "route_missing", "env_missing", "credential_unavailable"})}
        if include_evidence:
            result["evidence"] = {"profiles": evidence_profiles,
                                  "checked_at": datetime.now(timezone.utc).isoformat()}
        if defer_auth:
            result["deferred_auth"] = deferred_auth
        return cfg, report, result

    loaded = []
    for path, field in ((config_path, "configuration.file"), (report_path, "report.file")):
        try:
            loaded.append(_read(path))
        except (OSError, ValueError, UnicodeError, RecursionError, RuntimeError, TypeError):
            loaded.append(None)
            add("config_invalid", field, "Use a new regular JSON object file smaller than 8 MiB; links are not accepted.")
    cfg, report = loaded
    if cfg is None or report is None:
        return finish(cfg, report)
    try:
        inspected = cfg
        if defer_auth and isinstance(cfg.get("profiles"), dict):
            # Keep all non-authentication checks unchanged. Declaration shape
            # is checked separately below; only value resolution is deferred.
            inspected = dict(cfg, profiles={alias: {
                key: value for key, value in profile.items()
                if key not in {"key_env", "auth_default", "opencode_auth"}
            } if isinstance(profile, dict) else profile for alias, profile in cfg["profiles"].items()})
        initial = discovery.configuration_issues(inspected)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, RuntimeError):
        initial = {"config_invalid"}
    issues.update(initial)
    for issue in sorted(initial):
        if not issue.endswith("_affected"):
            add(issue, "configuration", diagnostics.ACTIONS[issue])
    try:
        for value, field in ((cfg, "configuration.credentials"), (report, "report.credentials")):
            if _has_secret_fields(value):
                add("config_invalid", field, "Use existing OpenCode references or variable names; remove credential/environment fields.")
        placeholders = discovery.placeholder_fields(cfg)
    except RecursionError:
        add("config_invalid", "configuration", "Use a shallow supported configuration structure.")
        return finish(cfg, report)
    if cfg.get("platform") != "macos-apple-silicon" or cfg.get("backend") != "metal":
        add("config_invalid", "configuration.platform", "Use the Apple Silicon platform and Metal backend supported by SMoA.")
    if "_setup" in cfg or report.get("kind") == "smoa-scaffold-v1":
        add("config_invalid", "configuration._setup", "Generate a real candidate through discovery; scaffold markers must not remain in a publishable candidate.")
    if placeholders:
        add("placeholders", "configuration", "Resolve remaining placeholder values before publishing.")
    profiles = cfg.get("profiles")
    if not isinstance(profiles, dict) or not 1 <= len(profiles) <= 128:
        add("config_invalid", "configuration.profiles", "Provide between one and 128 named candidate profiles.")
        return finish(cfg, report)
    if not all(_text(alias) for alias in profiles):
        add("config_invalid", "configuration.profiles", "Use nonempty profile names without control characters.")
    for field in ("sequence", "fallbacks"):
        mapping = cfg.get(field, {})
        try:
            if not isinstance(mapping, dict) or any(not isinstance(alias, str) or alias not in profiles for alias in mapping.values()):
                raise ValueError
            for phase in mapping:
                method.split_phase(phase)
            method.cycle_count(cfg.get("cycles", 2))
        except (ValueError, TypeError, KeyError):
            add("config_invalid", "configuration." + field, "Use valid phase names and references to existing profiles.")
    if not _absolute(cfg.get("repository")):
        add("repository_missing", "configuration.repository", "Select an existing absolute Git project directory.")
    checks = cfg.get("checks")
    if not isinstance(checks, list) or not checks or any(not isinstance(cmd, list) or not cmd or not all(_text(arg) for arg in cmd) for cmd in checks):
        add("checks_missing", "configuration.checks", "Provide a documented project check as an argument list; validation does not execute it.")

    recorded = report.get("profiles")
    if not isinstance(recorded, dict) or set(recorded) != set(profiles):
        add("config_invalid", "report.profiles", "Regenerate the report for the exact candidate profile set.")
        recorded = {}
    report_complete = report.get("configured") is True and report.get("diagnostic_code") == 0 and report.get("issues") == []
    if not report_complete and not (defer_auth and _auth_only_report(report)):
        add("config_invalid", "report.configured", "Regenerate discovery until the report is complete with diagnostic code zero.")
    if report.get("platform") != cfg.get("platform") or report.get("backend") != cfg.get("backend"):
        add("config_invalid", "report.platform", "Regenerate the report for this platform/backend configuration.")
    binaries = report.get("binaries") if isinstance(report.get("binaries"), dict) else {}
    model_rows = report.get("models") if isinstance(report.get("models"), list) else []

    paths = report.get("opencode_config_files")
    if paths is not None:
        if not isinstance(paths, list) or len(paths) > 128 or not all(_absolute(p) for p in paths):
            add("config_invalid", "report.opencode_config_files", "Record the bounded absolute paths of the OpenCode sources.")
            paths = []
        paths = [Path(p) for p in paths]
    else:
        repo = Path(cfg["repository"]) if _absolute(cfg.get("repository")) else Path.cwd()
        paths = local_providers.config_files(Path.home(), repo)
    for profile in profiles.values():
        reference = profile.get("opencode_auth") if isinstance(profile, dict) else None
        files = reference.get("files") if isinstance(reference, dict) else None
        if isinstance(files, list) and len(files) <= 128 and all(_absolute(path) for path in files):
            paths.extend(Path(path) for path in files)
    paths = list(dict.fromkeys(paths))
    if len(paths) > 128:
        add("config_invalid", "report.opencode_config_files", "Use at most 128 distinct OpenCode configuration sources.")
        paths = paths[:128]
    try:
        routes = local_providers.read(paths, compatible_only=True)
    except (OSError, ValueError, UnicodeError, TypeError, RuntimeError):
        routes = []

    fresh_weights, weights_checked = {}, set()
    for index, (alias, profile) in enumerate(profiles.items(), 1):
        if not isinstance(profile, dict):
            add("config_invalid", "profiles", "Replace the invalid profile with a supported engine profile.", index)
            continue
        engine = profile.get("engine")
        if engine not in _ENGINES:
            add("config_invalid", "profiles.engine", "Select a supported installed inference engine.", index)
            continue
        if defer_auth:
            try:
                if _auth_reference_shape(profile):
                    deferred_auth.append(index)
                    warnings.append({"profile": index, "kind": "deferred_auth", "message":
                        "Credential access will be checked by the runtime before this profile starts."})
            except (ValueError, OSError, TypeError, KeyError, AttributeError, RuntimeError):
                add("config_invalid", "profiles.authentication", "Use a valid public default, variable name or exact existing credential reference; only credential availability can be deferred.", index, engine)
        row = recorded.get(alias)
        row = row if isinstance(row, dict) else {}
        argv = profile.get("start")
        if not isinstance(argv, list) or not argv or not all(_text(arg) for arg in argv):
            add("config_invalid", "profiles.start", "Provide a literal nonempty command argument list.", index, engine)
            continue
        if any(arg.partition("=")[0].casefold() in _SECRET_OPTIONS for arg in argv):
            add("config_invalid", "profiles.start", "Remove credential arguments and use the credential-reference mechanism.", index, engine)
        try:
            metal.validate_profile(profile)
        except (ValueError, TypeError):
            add("config_invalid", "profiles.backend", "Use a Metal profile without conflicting backend arguments.", index, engine)
        available = _executable(argv[0])
        mounted = _mounted(argv[0])
        inspected = {}
        if engine == "omlx" and available:
            import omlx_installation
            inspected = omlx_installation.inspect_cli(Path(argv[0]), Path.home())
            available = inspected["available"]
            mounted = mounted or inspected.get("mounted_volume", False)
        evidence = None
        if include_evidence:
            reason = inspected.get("reason")
            evidence = {"weights_checked": False, "weights": None,
                        "executable": {
                            "available": bool(available), "requires_mount": bool(mounted),
                            "reason": reason if isinstance(reason, str) and reason in _CLI_REASONS else None,
                            "target_path": _evidence_path(inspected.get("target_path")),
                            "mount_point": _evidence_path(inspected.get("mount_point")),
                        }, "route_available": False}
            evidence_profiles[str(index)] = evidence
        if not available:
            add(engine + "_missing", "profiles.start", "Select an existing absolute server CLI; app shims must point to an available installation.", index, engine)
        if not _same_path(argv[0], binaries.get(engine)):
            add("config_invalid", "report.binaries", "Regenerate the report with the executable selected in this profile.", index, engine)
        opencode = profile.get("opencode_bin")
        if not _executable(opencode):
            add("opencode_missing", "profiles.opencode_bin", "Select the existing absolute OpenCode executable.", index, engine)
        if not _same_path(opencode, binaries.get("opencode")):
            add("config_invalid", "report.binaries", "Regenerate the report with this OpenCode executable.", index, engine)
        if "cwd" in profile and not _directory(profile["cwd"]):
            add("config_invalid", "profiles.cwd", "Use an existing absolute working directory.", index, engine)
        if mounted or _mounted(opencode) or _mounted(profile.get("cwd")):
            warnings.append({"profile": index, "kind": "mounted_volume", "message": "A configured path requires a mounted volume for each run; current availability is not a persistent installation."})

        host = _option(argv[1:], {"--host", "-H"})
        port = _option(argv[1:], {"--port", "-p"})
        if host not in {"127.0.0.1", "localhost"} or port != str(profile.get("port")):
            add("config_invalid", "profiles.start.endpoint", "Use one explicit localhost host and port matching the profile and route.", index, engine)
        if engine == "omlx":
            form_ok = (len(argv) > 1 and argv[1] == "serve" and "--headless" in argv
                       and not (Path(argv[0]).name == "oMLX" and "Contents" in Path(argv[0]).parts))
        elif engine == "unsloth":
            form_ok = len(argv) > 1 and argv[1] == "studio"
        else:
            name = Path(argv[0]).name
            form_ok = (name not in {"ds4", "ds4-agent"} and len(argv) > 1
                       and argv[1].startswith("-") and "--metal" in argv)
        if not form_ok:
            add("config_invalid", "profiles.start.form", "Use the managed headless server command, not a GUI launcher or interactive client.", index, engine)

        selected = row.get("selected")
        if not _absolute(selected):
            add("weights_missing", "report.profiles.selected", "Regenerate discovery with the exact installed weight path selected.", index, engine)
        else:
            try:
                path = Path(selected)
                if selected not in fresh_weights:
                    scanable = path.suffix.casefold() == ".gguf" or (path.is_dir() and (path / "config.json").is_file())
                    fresh_weights[selected] = model_inventory.scan([path]) if scanable else []
                    if scanable:
                        weights_checked.add(selected)
                complete = any(item.get("complete") is True and _same_path(item.get("path"), selected)
                               for item in fresh_weights[selected])
                if evidence is not None:
                    evidence["weights_checked"] = selected in weights_checked
                    selected_row = next((item for item in fresh_weights[selected]
                                         if isinstance(item, dict) and _same_path(item.get("path"), selected)), None)
                    evidence["weights"] = _weight_evidence(selected_row)
            except (OSError, ValueError, RuntimeError, TypeError):
                complete = False
            if not complete:
                add("weights_missing", "profiles.weights", "Select complete weights that still exist, then regenerate discovery.", index, engine)
            if not any(isinstance(item, dict) and item.get("complete") is True and _same_path(item.get("path"), selected) for item in model_rows):
                add("config_invalid", "report.models", "Regenerate the inventory for the selected weight variant.", index, engine)
            if engine == "unsloth":
                bound = _same_path(profile.get("studio_model_path"), selected)
            elif engine == "dwarfstar":
                bound = _same_path(_option(argv[1:], {"-m", "--model"}), selected)
            else:
                root = _option(argv[1:], {"--model-dir"})
                try:
                    bound = _directory(root) and Path(selected).resolve().is_relative_to(Path(root).resolve())
                except (OSError, RuntimeError, TypeError):
                    bound = False
            if not bound:
                add("config_invalid", "profiles.weights", "Make the runtime model path match the exact weight selection in the report.", index, engine)
            if _mounted(selected):
                warnings.append({"profile": index, "kind": "mounted_weights", "message": "Selected weights require a mounted volume for each run."})

        route_name = profile.get("opencode_model")
        candidates = [route for route in routes if route_name == route["provider"] + "/" + route["model"]
                      and route["server_id"] == profile.get("model") and route["port"] == profile.get("port")
                      and route.get("engine") in (None, engine)]
        if evidence is not None:
            evidence["route_available"] = len(candidates) == 1
        if len(candidates) != 1:
            add("route_missing", "profiles.opencode_model", "Select an existing local route matching this model ID, engine and port.", index, engine)
        reported_routes = row.get("routes")
        if not isinstance(reported_routes, list) or route_name not in reported_routes:
            add("config_invalid", "report.profiles.routes", "Regenerate discovery with the selected OpenCode route.", index, engine)
    return finish(cfg, report)


def validate(config_path: Path, report_path: Path, *, defer_auth=False):
    return load_and_validate(config_path, report_path, defer_auth=defer_auth)[2]
