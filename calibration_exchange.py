"""Portable, allowlisted calibration references. Never uploads or executes data."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile

import model_inventory
import supervision

SCHEMA_VERSION = 1
MAX_BYTES = 256 * 1024
MAX_FILES = 256
PROJECT = "https://github.com/chirale/smoa"
_VERSION = r"v?[0-9]+(?:\.[0-9]+){0,3}(?:[-+][A-Za-z0-9][A-Za-z0-9.-]{0,40})?"
_REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}/[A-Za-z0-9][A-Za-z0-9_.-]{0,159}"
_PROFILE_FIELDS = {
    "engine", "backend", "port", "model", "opencode_model", "key_env", "opencode_auth", "start", "cwd",
    "studio_model_path", "model_path", "omlx_check_residency", "context_tokens", "opencode_bin",
    "model_repository", "model_revision", "engine_version", "opencode_version",
}
_NUMERIC_FLAGS = {
    "--ctx", "--ctx-size", "--context-length", "--context-size", "--threads", "-t",
    "--threads-batch", "--batch-size", "--ubatch-size", "--parallel", "-np", "--kv-bits",
    "--kv-group-size", "--max-tokens", "--seed", "--n-gpu-layers", "-ngl", "--gpu-layers",
    "--temperature", "--temp", "--top-p", "--min-p", "--repeat-penalty",
}
_TRANSPORT_FLAGS = {"--host", "-H", "--port", "-p", "-m", "--model", "--model-dir",
                    "--api-key", "--api-key-file"}
_CODING_CHECKS = ("checks_completed", "checks_read_only", "file_edit_observed",
                  "only_expected_file_changed", "head_unchanged")
_ROLE_CHECKS = {
    "investigation": ("structured_response", "correct_location", "boundary_counterexample", "observed_results"),
    "plan": ("structured_response", "minimal_edit", "acceptance_cases"),
    "review": ("structured_response", "rejects_incomplete_fix", "counterexample_reproduces", "observed_results"),
    "make": _CODING_CHECKS,
}
_ROLE_SCOPES = {
    role: ("one OpenCode file-tool repair with external assertions" if role == "make"
           else f"one structured {role} microcase; no repository tools")
    for role in _ROLE_CHECKS
}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def _text(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def _integer(value, low=1, high=2**63 - 1):
    return value if type(value) is int and low <= value <= high else None


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 10**12 else None


def _machine(raw):
    raw = raw if isinstance(raw, dict) else {}
    return {
        "system": "Darwin" if raw.get("system") == "Darwin" else None,
        "release": _text(raw.get("release"), r"[0-9]{1,3}(?:\.[0-9]{1,3}){1,3}"),
        "machine": "arm64" if raw.get("machine") in ("arm64", "aarch64") else None,
        "processor": _text(raw.get("processor"), r"Apple M[1-9][0-9]*(?: (?:Pro|Max|Ultra))?"),
        "hardware_model": _text(raw.get("hardware_model"), r"(?:Mac(?:BookAir|BookPro|mini|Pro|Studio)?|iMac)[0-9]{1,3},[0-9]{1,3}"),
        "memory_bytes": _integer(raw.get("memory_bytes")),
        "cpu_cores": _integer(raw.get("cpu_cores"), high=1024),
        "gpu_cores": _integer(raw.get("gpu_cores"), high=4096),
    }


def _roots(profile):
    roots = [Path(profile[k]).expanduser() for k in ("model_path", "studio_model_path")
             if isinstance(profile.get(k), str)]
    argv = profile.get("start", [])
    for i, arg in enumerate(argv[:-1]):
        if arg not in {"-m", "--model", "--model-dir"}:
            continue
        path = Path(argv[i + 1]).expanduser()
        if not path.is_absolute():
            path = Path(profile.get("cwd", Path.cwd())) / path
        model = profile.get("model")
        if arg == "--model-dir" and isinstance(model, str) and (path / model).is_dir():
            path /= model
        roots.append(path)
    return list(dict.fromkeys(roots))


def _weights(rows):
    # More than one variant under a model root is ambiguous; never select one by name.
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    quant = meta.get("quantization")
    if row.get("complete") is not True or meta.get("status") != "ok" or not isinstance(quant, dict):
        return None
    fmt = row.get("format")
    if fmt == "gguf":
        cleaned = {"file_type": _integer(quant.get("file_type"), 0, 2**32-1),
                   "version": _integer(quant.get("version"), 0, 2**32-1)}
        # GGUF quantization version may be absent; file_type is the format's actual code.
        valid = cleaned["file_type"] is not None
    elif fmt == "safetensors":
        cleaned = {"bits": _integer(quant.get("bits"), 1, 64),
                   "group_size": _integer(quant.get("group_size"), 1, 2**20),
                   "method": _text(quant.get("method"), r"(?:affine|mxfp4|nvfp4|mxfp8|awq|gptq|bitsandbytes)")}
        valid = all(value is not None for value in cleaned.values())
    else:
        return None
    size = _integer(row.get("bytes"))
    return {"format": fmt, "quantization": cleaned, "bytes": size} if valid and size else None


def _options(profile):
    """Normalize known tuning, omit transport/secrets, reject unknown option semantics."""
    if any(key not in _PROFILE_FIELDS and not key.startswith("_") for key in profile):
        return None
    argv = profile.get("start")
    if not isinstance(argv, list) or not argv or not all(isinstance(v, str) for v in argv):
        return None
    args = argv[1:]
    if args and args[0] in {"serve", "studio"}:
        args = args[1:]
    result = {}
    i = 0
    while i < len(args):
        arg, separator, inline = args[i].partition("=")
        if arg in {"--headless", "--mmap", "--no-mmap", "--mlock"} and not separator:
            if arg in result:
                return None
            result[arg] = True
            i += 1
            continue
        if arg not in _TRANSPORT_FLAGS | _NUMERIC_FLAGS | {"--flash-attn", "-fa"}:
            return None
        if separator:
            value = inline
        elif i + 1 < len(args):
            i += 1
            value = args[i]
        else:
            return None
        if arg in _NUMERIC_FLAGS:
            if arg in result:
                return None
            try:
                number = float(value)
            except ValueError:
                return None
            if not math.isfinite(number) or not -1 <= number <= 10**9:
                return None
            result[arg] = int(number) if number.is_integer() else number
        elif arg in {"--flash-attn", "-fa"}:
            if value not in {"on", "off", "auto"} or arg in result:
                return None
            result[arg] = value
        i += 1
    return result


def _limits(cfg):
    raw = cfg.get("calibration", {})
    raw = raw if isinstance(raw, dict) else {}
    return {key: value if type(value := raw.get(key, default)) in (int, float)
            and math.isfinite(value) and 1 <= value <= 600 else None
            for key, default in (("load_timeout", 120), ("request_timeout", 30), ("agent_timeout", 120))}


def _profile(profile, rows):
    try:
        context = supervision.context_window(profile)
    except (KeyError, TypeError, ValueError):
        context = None
    return {
        "engine": profile.get("engine") if profile.get("engine") in {"omlx", "unsloth", "dwarfstar"} else None,
        "backend": "metal" if profile.get("backend", "metal") == "metal" else None,
        "engine_version": _text(profile.get("engine_version"), _VERSION),
        "opencode_version": _text(profile.get("opencode_version"), _VERSION),
        "model_repository": _text(profile.get("model_repository"), _REPOSITORY),
        "model_revision": _text(profile.get("model_revision"), r"[0-9a-f]{40}(?:[0-9a-f]{24})?"),
        "context_tokens": _integer(context, 512),
        "weights": _weights(rows),
        "options": _options(profile),
    }


def _selected(cfg):
    # Calibration covers candidates even before the user assigns them to a role.
    return list(cfg["profiles"].items())


def _match_key(cfg, machine, protocol, inventories=None):
    descriptions = []
    missing = []
    for index, (alias, profile) in enumerate(_selected(cfg), 1):
        rows = inventories.get(alias, []) if inventories is not None else model_inventory.scan(_roots(profile))
        description = _profile(profile, rows)
        descriptions.append((alias, description))
        missing.extend(f"profile[{index}].{key}" for key, value in description.items() if value is None)
    machine = _machine(machine)
    missing.extend("machine." + key for key, value in machine.items() if value is None)
    limits = _limits(cfg)
    missing.extend("limits." + key for key, value in limits.items() if value is None)
    if type(protocol) is not int or protocol not in {1, 2}:
        missing.append("protocol")
        protocol = None
    ordered = sorted((description for _, description in descriptions), key=_digest)
    if not ordered or len(ordered) > 64:
        missing.append("profiles")
    if len({_digest(row) for row in ordered}) != len(ordered):
        missing.append("duplicate_profiles")
    return {"protocol": protocol, "machine": machine, "limits": limits, "profiles": ordered}, descriptions, missing


def _role_measurements(row):
    roles = row.get("roles") if isinstance(row.get("roles"), dict) else {}
    result = {}
    for role, names in _ROLE_CHECKS.items():
        probe = roles.get(role) if isinstance(roles.get(role), dict) else {}
        # Maker evidence is the existing coding probe, whose checks are flat.
        checks = probe.get("checks") if isinstance(probe.get("checks"), dict) else probe if role == "make" else {}
        result[role] = {"passed": probe.get("passed") is True,
                        "seconds": _number(probe.get("seconds")),
                        "checks": {name: checks.get(name) is True for name in names},
                        "scope": _ROLE_SCOPES[role]}
    return result


def _measurement(row, description, protocol):
    metal = row.get("metal") if isinstance(row.get("metal"), dict) else {}
    result = {"profile": _digest(description),
              "state": row.get("state") if row.get("state") in {"passed", "failed", "blocked", "backend_unverified"} else "unknown",
              "metal_verified": metal.get("backend") == "metal" and metal.get("verified") is True,
              "startup_and_load_seconds": _number(row.get("startup_and_load_seconds")),
              "total_seconds": _number(row.get("total_seconds"))}
    for name in ("json", "coding"):
        check = row.get(name) if isinstance(row.get(name), dict) else {}
        result[name] = {"passed": check.get("passed") is True, "seconds": _number(check.get("seconds"))}
        if name == "json":
            result[name]["completion_tokens"] = _integer(check.get("completion_tokens"), 0, 10**9)
            result[name]["output_tokens_per_second"] = _number(check.get("output_tokens_per_second"))
        else:
            for field in _CODING_CHECKS:
                result[name][field] = check.get(field) is True
    if protocol == 2:
        result["roles"] = _role_measurements(row)
    return result


def _passed(row, protocol):
    return (row.get("state") == "passed" and row.get("metal_verified") is True
            and row["json"]["passed"] is True and row["coding"]["passed"] is True
            and all(row["coding"][field] is True for field in _CODING_CHECKS)
            and (protocol == 1 or protocol == 2 and all(
                row["roles"][role]["passed"] is True
                and row["roles"][role]["seconds"] is not None
                and all(row["roles"][role]["checks"].values()) for role in _ROLE_CHECKS)))


def build(cfg, report):
    rows = {row.get("alias"): row for row in report.get("profiles", []) if isinstance(row, dict)}
    key, descriptions, missing = _match_key(cfg, report.get("machine"), report.get("protocol"),
                                          {alias: row.get("weights", []) for alias, row in rows.items()})
    protocol = key["protocol"]
    measured = sorted((_measurement(rows.get(alias, {}), description, protocol)
                       for alias, description in descriptions), key=lambda row: row["profile"])
    identity_complete = not missing
    if report.get("state") != "completed" or not all(_passed(row, protocol) for row in measured):
        missing.append("successful_measurements")
    result = {"schema_version": SCHEMA_VERSION, "protocol": key.pop("protocol"),
              "source": "local_measurement", "match": key, "signature": None,
              "reuse_eligible": not missing, "missing": missing, "measurements": measured}
    if identity_complete:
        result["signature"] = _digest({"protocol": result["protocol"], **key})
    result["record_id"] = _digest(result)
    return result


def _write(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.chmod(temporary, 0o600)
            stream.write(text)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def export(cfg, report, out):
    """Write a public subset and a self-contained prompt; do not contact GitHub."""
    out = Path(out)
    payload = build(cfg, report)
    encoded = json.dumps(payload, indent=2, ensure_ascii=True, allow_nan=False) + "\n"
    report_path = out / "calibration-share.json"
    prompt_path = out / "calibration-github-prompt.md"
    _write(report_path, encoded)
    prompt = (
        f"Proponi una pull request al progetto {PROJECT} con il risultato di calibrazione qui sotto.\n"
        "Questo messaggio contiene l'intero file JSON: non richiedere allegati o percorsi del computer originale.\n"
        f"Destinazione proposta: calibrations/{payload['record_id']}.json.\n"
        "Prima di pubblicare, valida lo schema e il record_id SHA-256: calcolalo sul JSON senza record_id, "
        "serializzato con chiavi ordinate, separatori ',' e ':', ensure_ascii=true e allow_nan=false. "
        "Il digest rileva errori di copia, non certifica l'autore. Se stai leggendo una foto e il digest non "
        "corrisponde, chiedi una trascrizione corretta: non indovinare o correggere i valori misurati.\n"
        "Includi soltanto questo file. Non aggiungere log, configurazioni locali, credenziali o percorsi. "
        "Presentalo come riferimento condiviso, non come verifica eseguita sulla macchina di chi lo riutilizza. "
        "Mantieni reuse_eligible e i campi sconosciuti: non trasformare dati incompleti in risultati verificati.\n\n"
        "```json\n" + encoded + "```\n"
    )
    _write(prompt_path, prompt)
    return {"report": str(report_path), "prompt": str(prompt_path), "eligible": payload["reuse_eligible"],
            "missing": payload["missing"], "record_id": payload["record_id"]}


def _description_valid(row):
    if not isinstance(row, dict) or set(row) != {
            "engine", "backend", "engine_version", "opencode_version", "model_repository",
            "model_revision", "context_tokens", "weights", "options"}:
        return False
    patterns = {"engine_version": _VERSION, "opencode_version": _VERSION,
                "model_repository": _REPOSITORY, "model_revision": r"[0-9a-f]{40}(?:[0-9a-f]{24})?"}
    if any(row[key] is not None and _text(row[key], pattern) is None for key, pattern in patterns.items()):
        return False
    if row["engine"] not in (None, "dwarfstar", "omlx", "unsloth") or row["backend"] not in (None, "metal"):
        return False
    if row["context_tokens"] is not None and _integer(row["context_tokens"], 512) is None:
        return False
    weights = row["weights"]
    if weights is not None:
        if not isinstance(weights, dict) or set(weights) != {"format", "quantization", "bytes"}:
            return False
        if _integer(weights["bytes"]) is None or not isinstance(weights["quantization"], dict):
            return False
        quant = weights["quantization"]
        if weights["format"] == "gguf":
            if set(quant) != {"file_type", "version"} or _integer(quant["file_type"], 0, 2**32-1) is None:
                return False
            if quant["version"] is not None and _integer(quant["version"], 0, 2**32-1) is None:
                return False
        elif weights["format"] == "safetensors":
            if (set(quant) != {"bits", "group_size", "method"} or _integer(quant["bits"], 1, 64) is None
                    or _integer(quant["group_size"], 1, 2**20) is None
                    or _text(quant["method"], r"(?:affine|mxfp4|nvfp4|mxfp8|awq|gptq|bitsandbytes)") is None):
                return False
        else:
            return False
    options = row["options"]
    if options is not None:
        if not isinstance(options, dict) or len(options) > 40:
            return False
        for flag, option in options.items():
            if flag in _NUMERIC_FLAGS:
                if type(option) not in (int, float) or not math.isfinite(option) or not -1 <= option <= 10**9:
                    return False
            elif flag in {"--headless", "--mmap", "--no-mmap", "--mlock"}:
                if option is not True:
                    return False
            elif flag in {"--flash-attn", "-fa"}:
                if option not in {"on", "off", "auto"}:
                    return False
            else:
                return False
    return True


def _roles_valid(roles):
    if not isinstance(roles, dict) or set(roles) != set(_ROLE_CHECKS):
        return False
    for role, names in _ROLE_CHECKS.items():
        probe = roles[role]
        if not isinstance(probe, dict) or set(probe) != {"passed", "seconds", "checks", "scope"}:
            return False
        if type(probe["passed"]) is not bool or probe["scope"] != _ROLE_SCOPES[role]:
            return False
        if probe["seconds"] is not None and _number(probe["seconds"]) is None:
            return False
        if not isinstance(probe["checks"], dict) or set(probe["checks"]) != set(names):
            return False
        if any(type(value) is not bool for value in probe["checks"].values()):
            return False
    return True


def validate(value):
    """Validate complete or incomplete exports; reuse eligibility is a separate field."""
    try:
        if not isinstance(value, dict) or set(value) != {
                "schema_version", "protocol", "source", "match", "signature", "reuse_eligible",
                "missing", "measurements", "record_id"}:
            return False
        if value["schema_version"] != SCHEMA_VERSION or type(value["schema_version"]) is not int:
            return False
        if value["source"] != "local_measurement" or not (
                value["protocol"] is None or type(value["protocol"]) is int and value["protocol"] in {1, 2}):
            return False
        if value["record_id"] != _digest({key: item for key, item in value.items() if key != "record_id"}):
            return False
        key = value["match"]
        if set(key) != {"machine", "limits", "profiles"} or _machine(key["machine"]) != key["machine"]:
            return False
        if type(value["reuse_eligible"]) is not bool or not isinstance(value["missing"], list):
            return False
        if _limits({"calibration": key["limits"]}) != key["limits"]:
            return False
        if not isinstance(key["profiles"], list) or not 0 <= len(key["profiles"]) <= 64:
            return False
        if not all(_description_valid(row) for row in key["profiles"]):
            return False
        identity_complete = (value["protocol"] is not None and bool(key["profiles"])
                             and all(v is not None for v in key["machine"].values())
                             and all(v is not None for v in key["limits"].values())
                             and all(all(v is not None for v in row.values()) for row in key["profiles"])
                             and len({_digest(row) for row in key["profiles"]}) == len(key["profiles"]))
        expected_signature = _digest({"protocol": value["protocol"], **key}) if identity_complete else None
        if value["signature"] != expected_signature:
            return False
        for reason in value["missing"]:
            if not isinstance(reason, str) or not re.fullmatch(
                    r"(?:profile\[[1-9][0-9]*\]\.(?:engine|backend|engine_version|opencode_version|model_repository|"
                    r"model_revision|context_tokens|weights|options)|machine\.(?:system|release|machine|processor|"
                    r"hardware_model|memory_bytes|cpu_cores|gpu_cores)|limits\.(?:load_timeout|request_timeout|agent_timeout)|"
                    r"protocol|profiles|duplicate_profiles|successful_measurements)", reason):
                return False
        measured = value["measurements"]
        if not isinstance(measured, list) or len(measured) != len(key["profiles"]):
            return False
        expected = sorted(_digest(row) for row in key["profiles"])
        if sorted(row["profile"] for row in measured) != expected:
            return False
        for row in measured:
            fields = {"profile", "state", "metal_verified", "startup_and_load_seconds", "total_seconds", "json", "coding"}
            if value["protocol"] == 2:
                fields.add("roles")
                if not _roles_valid(row.get("roles")):
                    return False
            if set(row) != fields:
                return False
            if set(row["json"]) != {"passed", "seconds", "completion_tokens", "output_tokens_per_second"}:
                return False
            if set(row["coding"]) != {"passed", "seconds", "checks_completed", "checks_read_only", "file_edit_observed",
                                     "only_expected_file_changed", "head_unchanged"}:
                return False
            if row["state"] not in {"passed", "failed", "blocked", "backend_unverified", "unknown"}:
                return False
            if type(row["metal_verified"]) is not bool or type(row["json"]["passed"]) is not bool:
                return False
            if any(type(v) is not bool for k, v in row["coding"].items() if k != "seconds"):
                return False
            for item in (row["startup_and_load_seconds"], row["total_seconds"], row["json"]["seconds"],
                         row["json"]["output_tokens_per_second"], row["coding"]["seconds"]):
                if item is not None and _number(item) is None:
                    return False
            tokens = row["json"]["completion_tokens"]
            if tokens is not None and _integer(tokens, 0, 10**9) is None:
                return False
        return value["reuse_eligible"] == (identity_complete and not value["missing"]
                                          and all(_passed(row, value["protocol"]) for row in measured))
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return False


def find_match(cfg, machine, results_dir, *, protocol=1):
    """Find one reviewed local reference. No network, imports or service startup."""
    folder = Path(results_dir)
    if not folder.is_dir() or folder.is_symlink():
        return None
    matches = []
    try:
        paths = sorted(folder.glob("*.json"))
        if not paths or len(paths) > MAX_FILES:
            return None
        key, descriptions, missing = _match_key(cfg, machine, protocol)
        if missing:
            return None
        signature = _digest(key)
        for path in paths:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
                continue
            try:
                raw = path.read_bytes()
                if len(raw) > MAX_BYTES:
                    continue
                value = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            except (OSError, ValueError, UnicodeError, RecursionError):
                continue
            if validate(value) and value["signature"] == signature:
                matches.append((path, value))
    except OSError:
        return None
    if not matches or any(value["reuse_eligible"] is not True for _, value in matches):
        return None
    # Repeated successful trials naturally have different timings. Select one
    # deterministically; never aggregate them into a fabricated measurement.
    path, value = min(matches, key=lambda match: (match[1]["record_id"], str(match[0])))
    return {"path": str(path), "signature": signature, "record_id": value["record_id"],
            "measurements": value["measurements"], "source": "shared_reference", "matching_records": len(matches),
            # Local bindings let the selector display shared evidence under the
            # receiving machine's aliases. Neither mapping is in the public file.
            "profile_map": {alias: _digest(description) for alias, description in descriptions},
            "profile_descriptions": dict(descriptions)}
