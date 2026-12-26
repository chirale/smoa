"""Measured role proposals and explicit, reversible operator selection."""
from __future__ import annotations

import copy
import html
import json
import math
import os
from pathlib import Path
import tempfile

import method
import supervision

ROLES = ("investigation", "plan", "review", "make")
MAX_REPORT_BYTES = 4_000_000


def _role(phase):
    role, cycle = method.split_phase(phase)
    return "review" if role == "I" and cycle > 1 else {"I": "investigation", "P": "plan", "M": "make"}[role]


def _seconds(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def propose(cfg, report):
    """Pure proposal: successful microcase first, then observed case latency.

    `evidence_usable=False` disables scores from a stale or unbound report.
    Missing cases stay unknown; a successful Maker case never scores planning.
    """
    candidates = {}
    raw_rows = report.get("profiles", []) if isinstance(report, dict) else []
    rows = {}
    duplicated = set()
    for row in raw_rows if isinstance(raw_rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get("alias"), str):
            continue
        if row["alias"] in rows:
            duplicated.add(row["alias"])
        rows[row["alias"]] = row
    usable = report.get("evidence_usable", True) is True
    for alias, profile in cfg["profiles"].items():
        row = rows.get(alias, {})
        matching = (usable and alias not in duplicated and row.get("engine") == profile.get("engine")
                    and row.get("model") == profile.get("model"))
        verified = (matching and row.get("state") not in {"blocked", "backend_unverified"}
                    and isinstance(row.get("metal"), dict) and row["metal"].get("verified") is True
                    and row["metal"].get("backend") == "metal")
        measured = row.get("roles", {}) if verified and isinstance(row.get("roles"), dict) else {}
        scores = {}
        for role in ROLES:
            score = measured.get(role)
            known = isinstance(score, dict) and type(score.get("passed")) is bool
            scores[role] = {"status": ("passed" if score["passed"] else "failed") if known else "unknown",
                            "seconds": _seconds(score.get("seconds")) if known else None,
                            "checks": {name: result for name, result in score.get("checks", {}).items()
                                       if isinstance(name, str) and type(result) is bool}
                            if known and isinstance(score.get("checks"), dict) else {},
                            "scope": score.get("scope") if known and isinstance(score.get("scope"), str) else None}
        weights = row.get("weights", []) if matching else []
        quant = [weight.get("metadata", {}).get("quantization") for weight in weights
                 if isinstance(weight, dict) and isinstance(weight.get("metadata"), dict)] if isinstance(weights, list) else []
        try:
            context = supervision.context_window(profile)
        except (KeyError, TypeError, ValueError):
            context = None
        if verified and isinstance(measured.get("make"), dict) and not scores["make"]["checks"]:
            scores["make"]["checks"] = {key: value for key, value in measured["make"].items()
                                        if key in {"checks_completed", "checks_read_only", "file_edit_observed",
                                                   "only_expected_file_changed", "head_unchanged"} and type(value) is bool}
        candidates[alias] = {"model": profile.get("model"), "engine": profile.get("engine"),
                             "quantization": [value for value in quant if isinstance(value, dict)] or None,
                             "context_tokens": context, "roles": scores,
                             "startup_and_load_seconds": _seconds(row.get("startup_and_load_seconds")) if matching else None}
    choices = {}
    for phase in method.phases(cfg.get("cycles", 2)):
        role = _role(phase)
        template = phase if int(phase[1:]) <= 2 else phase[0] + "2"
        current = cfg.get("sequence", {}).get(phase, cfg.get("sequence", {}).get(template))
        eligible = [alias for alias, row in candidates.items() if row["roles"][role]["status"] == "passed"]
        ordered = sorted(eligible, key=lambda alias: (
            candidates[alias]["roles"][role]["seconds"] if candidates[alias]["roles"][role]["seconds"] is not None else math.inf,
            alias != current, alias))
        choices[phase] = {"role": role, "current": current, "recommended": ordered[0] if ordered else current,
                           "passing_candidates": ordered,
                           "basis": "passing case, then measured latency" if ordered else "no measured passing candidate; retain current assignment"}
    return {"source": report.get("source", "local_measurement"), "evidence_usable": usable,
            "evidence_note": report.get("evidence_note"), "phases": choices, "candidates": candidates,
            "limitations": ["One small case per role; these results do not establish general model quality.",
                            "Investigation, Plan and Review use structured inference requests without repository tools.",
                            "Make uses an OpenCode file edit checked by external assertions.",
                            "Latencies are single observations; loading is shown separately.",
                            "Unknown and failed profiles remain available for explicit manual selection.",
                            "Existing fallback assignments are unchanged."]}


def _cell(value):
    return html.escape(" ".join(str(value).split())).replace("|", "&#124;").replace("`", "&#96;")


def markdown(proposal):
    lines = ["# Calibration results and role proposals", "",
             f"Evidence source: {_cell(proposal['source'])}.", ""]
    if proposal.get("evidence_note"):
        lines += [_cell(proposal["evidence_note"]), ""]
    lines += ["Each result applies only to its measured microcase. Unknown means the case was not measured or the evidence does not match this configuration.", "",
              "| Profile | Model | Engine | Quantization | Context | Load seconds | Investigation | Plan | Review | Make |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for alias, row in proposal["candidates"].items():
        cells = [alias, row["model"], row["engine"], json.dumps(row["quantization"], sort_keys=True) if row["quantization"] else "unknown",
                 row["context_tokens"] or "unknown", row["startup_and_load_seconds"] if row["startup_and_load_seconds"] is not None else "unknown"]
        for role in ROLES:
            result = row["roles"][role]
            cells.append(result["status"] + (f" ({result['seconds']:g}s)" if result["seconds"] is not None else ""))
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    lines += ["", "| Phase | Role case | Current | Proposed | Basis |", "| --- | --- | --- | --- | --- |"]
    for phase, choice in proposal["phases"].items():
        lines.append("| " + " | ".join(_cell(cell) for cell in (
            phase, choice["role"], choice["current"] or "unassigned", choice["recommended"] or "unassigned", choice["basis"])) + " |")
    lines += ["", "## Per-case evidence", ""]
    for alias, row in proposal["candidates"].items():
        for role in ROLES:
            result = row["roles"][role]
            checks = ", ".join(f"{name}={'pass' if passed else 'fail'}" for name, passed in result["checks"].items()) or "no individual checks recorded"
            lines.append(f"- {_cell(alias)} / {role}: {_cell(result['status'])}; {_cell(checks)}. {_cell(result['scope'] or 'Scope unknown.')}")
    lines += ["", *["- " + item for item in proposal["limitations"]], ""]
    return "\n".join(lines)


def _write(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as fp:
        temporary = Path(fp.name)
        os.chmod(temporary, 0o600)
        fp.write(text)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _report(cfg, state):
    import calibration
    if state.get("state") == "shared_reference":
        reference = state.get("reference", {})
        match = None
        if isinstance(reference, dict) and isinstance(reference.get("path"), str):
            match = calibration.calibration_exchange.find_match(
                cfg, calibration.machine(), Path(reference["path"]).parent, protocol=calibration.PROTOCOL)
        if (match is not None and match.get("record_id") == reference.get("record_id")
                and isinstance(match.get("profile_map"), dict)):
            measured = {row.get("profile"): row for row in match.get("measurements", []) if isinstance(row, dict)}
            descriptions = match.get("profile_descriptions", {})
            rows = []
            for alias, profile in cfg["profiles"].items():
                row = measured.get(match["profile_map"].get(alias), {})
                description = descriptions.get(alias, {}) if isinstance(descriptions, dict) else {}
                weights = description.get("weights") if isinstance(description, dict) else None
                rows.append({"alias": alias, "model": profile.get("model"), "engine": profile.get("engine"),
                             "state": row.get("state"), "roles": row.get("roles", {}),
                             "startup_and_load_seconds": row.get("startup_and_load_seconds"),
                             "metal": {"backend": "metal", "verified": row.get("metal_verified") is True},
                             "weights": [{"metadata": {"quantization": weights.get("quantization")}}]
                             if isinstance(weights, dict) else []})
            return {"source": "shared_reference", "profiles": rows, "evidence_usable": True,
                    "evidence_note": "Measured elsewhere on a matching configuration. Runtime Metal/model checks still run here; missing role scores stay unknown."}
        # Public references may carry fewer fields. Do not turn JSON/Make
        # success into invented Investigation, Plan, or Review scores.
        return {"source": "shared_reference", "profiles": [], "evidence_usable": False,
                "evidence_note": "Shared reference has no locally bound role scores; choose manually or run a local benchmark."}
    report = {}
    if isinstance(state.get("report"), str):
        try:
            path = Path(state["report"])
            if path.is_file() and path.stat().st_size <= MAX_REPORT_BYTES:
                with path.open("rb") as fp:
                    raw = fp.read(MAX_REPORT_BYTES + 1)
                if len(raw) <= MAX_REPORT_BYTES:
                    value = json.loads(raw)
                    if isinstance(value, dict):
                        report = value
        except (OSError, ValueError, RecursionError):
            pass
    usable = (report.get("state") == "completed" and report.get("protocol") == calibration.PROTOCOL
              and report.get("fingerprint") == calibration.identity(cfg))
    return dict(report, source="local_measurement", evidence_usable=usable,
                evidence_note=None if usable else "No current matching completed calibration report. Stale, incomplete, or missing role evidence is unknown.")


def configure(cfg, state, out, *, interactive=False, reusable=None):
    """Show a concrete proposal, then apply only an explicit final yes.

    Return the original cfg object on noninteractive/keep/EOF. A confirmed
    mapping returns a copy and writes role-selection.json; original files and
    fallback assignments are not modified. When candidates have been filtered,
    reusable supplies the full configuration to preserve inactive assignments
    and their profiles; only the displayed phases are updated.
    """
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    proposal = propose(cfg, _report(cfg, state))
    summary = markdown(proposal)
    _write(out / "role-results.md", summary)
    _write(out / "role-proposal.json", json.dumps(proposal, indent=2) + "\n")
    print(summary, flush=True)
    if not interactive:
        print("Role mapping unchanged. Use the interactive roles command to confirm or change it.", flush=True)
        return cfg
    selected = {phase: choice["recommended"] for phase, choice in proposal["phases"].items()}
    while True:
        print("Proposed mapping: " + ", ".join(f"{phase}={alias or 'unassigned'}" for phase, alias in selected.items()), flush=True)
        try:
            answer = input("Apply this mapping? [yes / change / keep (default)] > ").strip().lower()
        except EOFError:
            return cfg
        if answer in {"", "keep", "no", "cancel"}:
            return cfg
        if answer == "change":
            print("Configured profiles: " + ", ".join(cfg["profiles"]), flush=True)
            try:
                phase = input("Phase to change > ").strip().upper()
                if phase not in selected:
                    print("Choose one of: " + ", ".join(selected), flush=True)
                    continue
                alias = input(f"Profile for {phase} > ").strip()
            except EOFError:
                return cfg
            if alias not in cfg["profiles"]:
                print("Choose an existing configured profile.", flush=True)
                continue
            selected[phase] = alias
            score = proposal["candidates"][alias]["roles"][_role(phase)]["status"]
            print(f"{phase}={alias}: measured role result {score}. Confirm the complete mapping to apply it.", flush=True)
            continue
        if answer in {"yes", "y"}:
            if any(alias not in cfg["profiles"] for alias in selected.values()):
                print("Every phase needs a configured profile. Choose change to fill unassigned phases.", flush=True)
                continue
            chosen = copy.deepcopy(cfg if reusable is None else reusable)
            chosen["cycles"] = cfg.get("cycles", 2)
            chosen["profiles"].update(copy.deepcopy(cfg["profiles"]))
            chosen.setdefault("sequence", {}).update(selected)
            _write(out / "role-selection.json", json.dumps({"state": "confirmed", "sequence": chosen["sequence"],
                   "source": proposal["source"], "fallbacks_unchanged": True}, indent=2) + "\n")
            return chosen
        print("Enter yes, change or keep.", flush=True)
