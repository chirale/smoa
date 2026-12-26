"""Pure, bounded system-card snapshots and terminal views of static evidence."""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import re
import shlex
import unicodedata
from urllib.parse import urlsplit, urlunsplit

import supervision


_LIMIT = 128
_MAX_INTEGER = 2 ** 63 - 1
_SECRET = re.compile(r"(?i)(?:api[-_]?key|token|password|passwd|authorization|secret|credential)")
_URL = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>]+")
_ASSIGNMENT = re.compile(r"(?i)(\b[\w-]*(?:api[-_]?key|token|password|passwd|authorization|secret|credential)[\w-]*\s*=)[^\s]+")


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    # Files are bounded by setup_validation. Do not silently drop a finding or
    # inventory entry here: both affect what the card claims is available.
    return value if isinstance(value, list) else []


def _url(match):
    try:
        parts = urlsplit(match.group(0))
        hostname = parts.hostname or ""
        if ":" in hostname:
            hostname = "[" + hostname + "]"
        authority = hostname + (":" + str(parts.port) if parts.port is not None else "")
        return urlunsplit((parts.scheme, authority, parts.path, "", ""))
    except ValueError:
        return "[URL omitted]"


def _text(value):
    if not isinstance(value, (str, Path)):
        return None
    # Controls, ANSI escapes and Unicode direction/format controls are data.
    value = "".join(c for c in str(value)[:8192] if not unicodedata.category(c).startswith("C"))
    value = _ASSIGNMENT.sub(r"\1[redacted]", _URL.sub(_url, value))
    return value.strip() or None


def _integer(value, *, minimum=0):
    return value if type(value) is int and minimum <= value <= _MAX_INTEGER else None


def _boolean(value):
    return value if type(value) is bool else None


def _check_command(argv):
    """Display argv without exposing common secret flags or inline programs."""
    if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv):
        return None
    words = []
    redact_next = False
    inline_next = False
    for argument in argv[:_LIMIT]:
        if redact_next or inline_next:
            words.append("[inline program omitted]" if inline_next else "[redacted]")
            redact_next = inline_next = False
            continue
        key, equals, _ = argument.partition("=")
        if key.startswith(("-", "/")) and (_SECRET.search(key) or key.casefold() in {"-h", "--header", "--headers", "--key", "--auth"}):
            words.append((_text(key) or "[option]") + ("=[redacted]" if equals else ""))
            redact_next = not equals
        elif key.casefold() in {"-c", "-e", "--eval", "-command", "-encodedcommand"}:
            words.append((_text(key) or "[option]") + ("=[inline program omitted]" if equals else ""))
            inline_next = not equals
        else:
            words.append(_text(argument) or "")
    return shlex.join(words)


def _quantization(value):
    quant = _mapping(value)
    label = _text(quant.get("label"))
    bits = _integer(quant.get("bits"), minimum=1)
    file_type = _integer(quant.get("file_type"))
    parts = [label] if label else ([f"{bits}-bit"] if bits else [])
    method = _text(quant.get("method"))
    if method:
        parts.append(method)
    group = _integer(quant.get("group_size"), minimum=1)
    if group:
        parts.append(f"group size {group}")
    if file_type is not None:
        parts.append(f"file_type {file_type}")
    version = _integer(quant.get("version"))
    if version is not None:
        if not parts:
            parts.append("not determined")
        parts.append(f"version {version}")
    return "; ".join(parts) or None


def _weights(row, source, *, fallback_path=None):
    row = _mapping(row)
    metadata = _mapping(row.get("metadata"))
    return {
        "path": _text(row.get("path")) or _text(fallback_path),
        "name": _text(row.get("name")),
        "format": row.get("format") if row.get("format") in ("gguf", "safetensors") else None,
        "bytes": _integer(row.get("bytes")), "complete": _boolean(row.get("complete")),
        "architecture": _text(metadata.get("architecture")),
        "quantization_label": _quantization(metadata.get("quantization")),
        "metadata_status": metadata.get("status") if metadata.get("status") in ("ok", "partial", "unreadable", "unknown") else "unknown",
        "source": source, "metadata_source": _text(metadata.get("source")),
    }


def _finding(row):
    row = _mapping(row)
    finding = {key: _text(row.get(key)) for key in ("issue", "field", "action")}
    if not any(finding.values()):
        return None
    profile = _integer(row.get("profile"), minimum=1)
    if profile is not None:
        finding["profile"] = profile
    return finding


def _warnings(rows, index=None):
    result = []
    for row in _list(rows):
        if isinstance(row, dict):
            if row.get("profile") != index:
                continue
            value = row.get("message")
        elif index is None:
            value = row
        else:
            continue
        value = _text(value)
        if value and value not in result:
            result.append(value)
    return result


def _profile_label(findings, evidence, ready):
    issues = {row.get("issue") for row in findings}
    executable = _mapping(evidence.get("executable"))
    if executable.get("available") is False or issues & {"omlx_missing", "dwarfstar_missing", "unsloth_missing"}:
        return "blocked", "CLI unavailable"
    if issues & {"weights_missing", "weights_ambiguous"}:
        return "blocked", "Weights need attention"
    if evidence.get("route_available") is False or issues & {"route_missing", "route_ambiguous"}:
        return "blocked", "Route unavailable"
    if issues & {"credential_unavailable", "env_missing"}:
        return "blocked", "Credentials unavailable"
    if findings:
        return "blocked", "Profile needs repair"
    if ready:
        return "ready", "Ready for calibration"
    return "unknown", "Verification incomplete"


def build_snapshot(cfg, report, validation, *, config_path, report_path, hardware, captured_at=None):
    """Normalize existing evidence only; never scan, read files or run commands."""
    available = isinstance(cfg, dict) and isinstance(report, dict)
    cfg, report, validation, hardware = map(_mapping, (cfg, report, validation, hardware))
    evidence = _mapping(validation.get("evidence"))
    valid = validation.get("valid") is True and available
    findings = [item for row in _list(validation.get("findings")) if (item := _finding(row))]
    state = "ready" if valid else "needs_attention" if available else "unavailable"
    status_label = {"ready": "Ready for calibration", "needs_attention": "Setup needs attention", "unavailable": "Setup unavailable"}[state]
    recorded = _mapping(report.get("profiles"))
    model_rows = [row for row in _list(report.get("models")) if isinstance(row, dict)]
    model_by_path = {row["path"]: row for row in model_rows if isinstance(row.get("path"), str)}
    selected_paths = set()
    profiles = []
    sequence = _mapping(cfg.get("sequence"))
    raw_profiles = list(_mapping(cfg.get("profiles")).items())[:_LIMIT]
    evidence_profiles = _mapping(evidence.get("profiles"))
    for index, (alias, raw_profile) in enumerate(raw_profiles, 1):
        profile = _mapping(raw_profile)
        info = _mapping(recorded.get(alias))
        observed = _mapping(evidence_profiles.get(str(index)))
        selected = info.get("selected") if isinstance(info.get("selected"), str) else None
        if selected:
            selected_paths.add(selected)
        local_findings = [row for row in findings if row.get("profile") == index]
        weight_findings = any(row.get("issue") == "weights_missing" for row in local_findings)
        if observed.get("weights_checked") is True or (observed and weight_findings):
            weight = _weights(observed.get("weights"), "current_validation", fallback_path=selected)
            if not isinstance(observed.get("weights"), dict):
                weight["complete"] = False if observed.get("weights_checked") is True else None
        elif selected in model_by_path:
            weight = _weights(model_by_path[selected], "saved_report")
        else:
            weight = _weights(None, "unavailable", fallback_path=selected)
        executable = _mapping(observed.get("executable"))
        argv = profile.get("start")
        path = _text(argv[0]) if isinstance(argv, list) and argv else None
        observed_ready = (observed.get("weights_checked") is True and weight.get("complete") is True
                          and executable.get("available") is True and observed.get("route_available") is True)
        # A global credential/configuration error cannot be waived by file presence.
        blocking_global = any(row.get("profile") is None and row.get("issue") not in {"checks_missing", "repository_missing"} for row in findings)
        ready = bool(profile) and (valid or (observed_ready and not blocking_global))
        profile_state, label = _profile_label(local_findings, observed, ready)
        try:
            context = supervision.context_window(profile)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            context = None
        context = _integer(context, minimum=512)
        assignments = [_text(phase) for phase, target in list(sequence.items())[:_LIMIT]
                       if target == alias and isinstance(phase, str) and re.fullmatch(r"[IPM][1-9][0-9]*", phase)]
        profiles.append({
            "alias": _text(alias) or f"Profile {index}", "model": _text(profile.get("model")),
            "engine": profile.get("engine") if profile.get("engine") in ("omlx", "unsloth", "dwarfstar") else None,
            "state": profile_state, "status_label": label, "findings": local_findings,
            "warnings": _warnings(validation.get("warnings"), index), "weights": weight,
            "executable": {"path": path, "available": _boolean(executable.get("available")),
                "requires_mount": _boolean(executable.get("requires_mount")),
                **{key: _text(executable.get(key)) for key in ("reason", "target_path", "mount_point")}},
            "opencode_path": _text(profile.get("opencode_bin")),
            "route": {"id": _text(profile.get("opencode_model")), "port": _integer(profile.get("port"), minimum=1),
                      "available": _boolean(observed.get("route_available"))},
            "context_tokens": context,
            "roles": {"state": "saved" if assignments else "unassigned", "assignments": assignments},
            "runtime_verified": False,
        })
    inventory = [_weights(row, "saved_report") for row in model_rows
                 if not isinstance(row.get("path"), str) or row.get("path") not in selected_paths]
    checks = [{"command": command, "status": "configured_not_run"}
              for argv in _list(cfg.get("checks")) if (command := _check_command(argv))]
    return {
        "schema": "smoa-system-card-v1",
        "captured_at": _text(captured_at) or _text(evidence.get("checked_at")) or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": {"config": _text(config_path), "report": _text(report_path)},
        "status": {"state": state, "label": status_label, "valid": valid,
            "diagnostic_code": _integer(validation.get("diagnostic_code")),
            "findings": findings, "warnings": _warnings(validation.get("warnings"))},
        "hardware": {"system": _text(hardware.get("system")), "release": _text(hardware.get("release")),
            "architecture": _text(hardware.get("machine")), "model": _text(hardware.get("hardware_model")),
            "processor": _text(hardware.get("processor")),
            **{key: _integer(hardware.get(key), minimum=1) for key in ("memory_bytes", "cpu_cores", "gpu_cores")}},
        "project": {"path": _text(cfg.get("repository")), "checks": checks,
                    "checks_status": "configured_not_run" if checks else "not_configured"},
        "profiles": profiles, "inventory": inventory,
        "totals": {"profiles": len(profiles), "ready_profiles": sum(p["state"] == "ready" for p in profiles),
                   "inventory_items": len(model_rows), "unselected_items": len(inventory)},
    }


def _display(value):
    return _text(value) if isinstance(value, (str, Path)) and _text(value) else str(value) if type(value) in (int, float) else "not reported"


def _size(value):
    # Compare before isfinite: converting an arbitrary JSON integer to float
    # can overflow even though the integer itself is a valid Python number.
    if type(value) not in (int, float) or not 0 <= value <= _MAX_INTEGER:
        return "not reported"
    return f"{value / 1024 ** 3:.1f} GiB" if math.isfinite(value) else "not reported"


def _columns(text):
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def _wrap(text, width):
    """Word wrapping counts terminal cells, including wide model identifiers."""
    if not text:
        return [""]
    indent = " " * min(len(text) - len(text.lstrip()), width // 3)
    words = text.strip().split()
    lines, line = [], indent
    for word in words:
        if line.strip() and _columns(line + " " + word) <= width:
            line += " " + word
            continue
        if line.strip():
            lines.append(line)
            line = indent
        for char in word:
            if _columns(line + char) > width:
                lines.append(line)
                line = indent
            line += char
    if line.strip():
        lines.append(line)
    return lines


def render_terminal(snapshot, *, details=False, inventory=False, width=80):
    """Render a snapshot without collecting hardware or refreshing files."""
    width = max(20, min(240, width if type(width) is int else 80))
    status, host, project = (_mapping(snapshot.get(key)) for key in ("status", "hardware", "project"))
    lines = ["", "SMoA — " + _display(status.get("label")),
             "Static configuration check; inference has not been verified.",
             "Snapshot: " + _display(snapshot.get("captured_at")),
             f"Machine: {_display(host.get('model'))} | {_display(host.get('processor'))}",
             f"System: {_display(host.get('system'))} {_display(host.get('release'))} | CPU architecture: {_display(host.get('architecture'))}",
             f"Memory: {_size(host.get('memory_bytes'))} | CPU cores: {_display(host.get('cpu_cores'))} | GPU cores: {_display(host.get('gpu_cores'))}",
             "Project: " + _display(project.get("path")), "", "Selected profiles:"]
    for profile in _list(snapshot.get("profiles")):
        weights = _mapping(profile.get("weights"))
        roles = _mapping(profile.get("roles"))
        role_text = ("saved assignments " + ", ".join(roles.get("assignments", []))) if roles.get("state") == "saved" else "unassigned; to calibrate"
        lines += [f"  {_display(profile.get('alias'))} | {_display(profile.get('model'))}",
                  f"    {_display(profile.get('engine'))} | {_display(weights.get('format'))} | Quantization: {_display(weights.get('quantization_label'))}",
                  f"    {_display(profile.get('status_label'))} | Model architecture: {_display(weights.get('architecture'))}",
                  f"    Weights on disk: {_size(weights.get('bytes'))} | Configured context: {_display(profile.get('context_tokens'))} tokens",
                  f"    I/P/M: {role_text}"]
        metadata_state = weights.get("metadata_status")
        if metadata_state != "ok":
            lines.append("    Metadata: " + _display(metadata_state) + "; unknown metadata alone does not invalidate weights.")
        if weights.get("source") != "current_validation":
            lines.append("    Weight metadata source: " + _display(weights.get("source")))
        for finding in _list(profile.get("findings")):
            lines.append("    Action: " + _display(finding.get("action")))
        for warning in _list(profile.get("warnings")):
            lines.append("    Note: " + _display(warning))
        if details:
            executable, route = _mapping(profile.get("executable")), _mapping(profile.get("route"))
            lines += ["    Executable: " + _display(executable.get("path")),
                      "    OpenCode: " + _display(profile.get("opencode_path")),
                      f"    Route: {_display(route.get('id'))} | Port: {_display(route.get('port'))}",
                      "    Weights: " + _display(weights.get("path")),
                      "    Metadata file: " + _display(weights.get("metadata_source")),
                      "    Metadata observed through: " + _display(weights.get("source"))]
            if executable.get("requires_mount") or executable.get("mount_point"):
                lines.append("    Required mount: " + _display(executable.get("mount_point")))
            if executable.get("reason"):
                lines.append("    Executable observation: " + _display(executable.get("reason")))
    if not snapshot.get("profiles"):
        lines.append("  No readable profiles available.")
    lines += ["", "Project checks: " + ("configured; not run" if project.get("checks") else "not configured")]
    for check in _list(project.get("checks")):
        lines.append("  " + _display(check.get("command")))
    for finding in _list(status.get("findings")):
        if finding.get("profile") is None:
            lines.append("Action: " + _display(finding.get("action")))
    for warning in _list(status.get("warnings")):
        lines.append("Note: " + _display(warning))
    if inventory:
        lines += ["", "Unselected inventory (saved report; not freshly verified):"]
        for weights in _list(snapshot.get("inventory")):
            completeness = "complete in report" if weights.get("complete") is True else "incomplete in report" if weights.get("complete") is False else "completeness not reported"
            lines += ["  " + _display(weights.get("name") or weights.get("path")),
                      f"    {_display(weights.get('format'))} | {_display(weights.get('quantization_label'))} | {completeness}"]
            if details:
                lines.append("    Weights: " + _display(weights.get("path")))
        if not snapshot.get("inventory"):
            lines.append("  No additional entries recorded.")
    elif _mapping(snapshot.get("totals")).get("unselected_items"):
        lines.append(f"Additional inventory entries: {snapshot['totals']['unselected_items']} (--inventory)")
    if details:
        source = _mapping(snapshot.get("source"))
        lines += ["Configuration: " + _display(source.get("config")), "Discovery report: " + _display(source.get("report"))]
    if status.get("valid"):
        lines.append("Static validation passed. No inference services or project checks were started.")
    else:
        lines.append("SMoA diagnostic code: " + _display(status.get("diagnostic_code")))
    lines += ["I = Investigation | P = Plan | M = Make",
              "Role assignments are saved choices, not proof of measured performance; unassigned roles require calibration."]
    return "\n".join(part for line in lines for part in _wrap(line, width))
