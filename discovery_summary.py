"""Compact discovery views with omission counts."""
from __future__ import annotations


ITEM_LIMIT = 20
CHOICE_LIMIT = 5
SERVICES = ("unsloth", "omlx", "dwarfstar", "opencode")


def summarize(config, report, *, report_path=None):
    """Select decision-relevant fields, with explicit counts for every omission.

    Credentials, launch/check commands, history and verbose metadata are never
    copied. Limits affect this view only, not discovery or candidate selection.
    """
    omitted = {}

    def bounded(values, label, limit=ITEM_LIMIT):
        values = list(values)
        if len(values) > limit:
            omitted[label] = len(values) - limit
        return values[:limit]

    profiles = report.get("profiles", {})
    configs = config.get("profiles", {})
    selected = {row.get("selected") for row in profiles.values() if row.get("selected")}
    selected_routes = {row.get("opencode_model") for row in configs.values() if row.get("opencode_model")}
    models = sorted(report.get("models", []), key=lambda row: (
        row.get("path") not in selected, row.get("path", "")))
    routes = sorted(report.get("local_providers", []), key=lambda row: (
        row["provider"] + "/" + row["model"] not in selected_routes,
        row["provider"], row["model"]))
    result = {
        "kind": "smoa-discovery-summary-v1",
        "configured": report.get("configured", False),
        "diagnostic_code": report.get("diagnostic_code"),
        "issues": bounded(report.get("issues", []), "issues", 32),
        "missing": bounded(report.get("missing", []), "missing"),
        "checks_configured": bool(config.get("checks")),
        "history_mode": report.get("history_mode", "excluded"),
        "required_env": bounded(report.get("required_env", []), "required_env"),
        "env_missing": bounded(report.get("env_missing", []), "env_missing"),
        "credential_missing_profiles": bounded(sorted(report.get("auth_missing", {})), "credential_missing_profiles"),
        "opencode_config_files": bounded(report.get("opencode_config_files", []), "opencode_config_files", CHOICE_LIMIT),
        "binaries": {name: report.get("binaries", {}).get(name) for name in SERVICES},
        "binary_candidates": {},
        "executable_search_truncated": [name for name in SERVICES
            if report.get("executable_search", {}).get(name, {}).get("truncated")],
        "models": [], "routes": [], "profiles": {},
        "totals": {"models": len(models), "routes": len(routes), "profiles": len(profiles)},
        "omitted": omitted,
        "full_report": str(report_path) if report_path is not None else None,
        "more": ("Omitted entries are not absent. Inspect relevant entries in full_report; for inventory-only, "
                 "rerun without --summary into a local file. Use --models/--select/--route/--bin to narrow unresolved choices."),
    }
    if "filegnos" in report:
        source = report["filegnos"]
        result["filegnos"] = {"indexed_roots": len(source["indexed_roots"]),
                              "checkpoint_count": source.get("checkpoint_count"),
                              "coverage_gaps": len(source.get("coverage_gaps", [])),
                              "metadata_reused": source["metadata_reused"],
                              "metadata_note": source["metadata_note"],
                              "freshness": source["freshness"]}
    if "engines" in report:
        result["host"] = report["host"]
        result["engines"] = bounded(report["engines"], "engines")
        result["totals"]["engines"] = len(report["engines"])
    inventory = report.get("command_inventory", {})
    commands = sorted(inventory.get("commands", []), key=lambda row: (
        not row.get("requested", False), not row.get("under_home", False),
        row.get("path_index", 0), row.get("name", ""), row.get("path", "")))
    result["commands"] = [{key: row.get(key) for key in
        ("name", "path", "status", "executable", "effective", "shadowed_by", "link_target")}
        for row in bounded(commands, "commands")]
    result["totals"]["commands"] = len(commands)
    result["commands_truncated"] = inventory.get("truncated", False)
    result["unavailable_commands"] = bounded(inventory.get("unavailable_requested", []), "unavailable_commands")
    result["command_status_note"] = "PATH metadata only; presence is independent of OpenCode and does not prove runtime usability."
    result["installations"] = {}
    for name in ("omlx",):
        rows = [row for row in report.get("installations", {}).get(name, [])
                if row.get("command_exists") or row.get("mounted_volume")]
        if rows:
            result["installations"][name] = [{key: row.get(key) for key in (
                "command_path", "command_exists", "available", "target_path", "target_exists",
                "mounted_volume", "mount_point", "reason")}
                for row in bounded(rows, "installations." + name, CHOICE_LIMIT)]
    for service in SERVICES:
        scan = report.get("executable_search", {}).get(service, {})
        if scan.get("roots"):
            prefix = "executable_search." + service + "."
            search = {
                "roots": [{key: row.get(key) for key in ("path", "resolved_path")}
                          for row in bounded(scan.get("roots", []), prefix + "roots", CHOICE_LIMIT)],
                "truncated": scan.get("truncated", False),
                "truncation_reasons": bounded(scan.get("truncation_reasons", []), prefix + "truncation_reasons"),
                "truncation_details": [{key: row.get(key) for key in ("reason", "path")}
                    for row in bounded(scan.get("truncation_details", []), prefix + "truncation_details", CHOICE_LIMIT)],
                "not_executable": bounded(scan.get("not_executable", []), prefix + "not_executable", CHOICE_LIMIT),
                "counts": {key: scan.get("counts", {}).get(key) for key in
                           ("entries_seen", "directories_scanned", "candidates", "not_executable")},
                "limits": {key: scan.get("limits", {}).get(key) for key in ("max_depth", "max_entries")},
            }
            for field in ("truncation_details", "not_executable"):
                extra = scan.get(field + "_omitted", 0)
                if type(extra) is int and extra > 0:
                    omitted[prefix + field] = omitted.get(prefix + field, 0) + extra
            result.setdefault("executable_search", {})[service] = search
        hints = set(report.get("binary_hints", {}).get(service, []))
        hints.update(report.get("executable_search", {}).get(service, {}).get("candidates", []))
        if hints:
            result["binary_candidates"][service] = bounded(sorted(hints), "binary_candidates." + service, CHOICE_LIMIT)
    for row in bounded(models, "models"):
        item = {key: row.get(key) for key in ("path", "name", "format", "bytes", "complete")}
        item.update({k: row[k] for k in ("selectable", "store", "role", "download_status", "missing_config",
                                          "format_candidates", "store_engine_present") if k in row})
        metadata = row.get("metadata", {})
        if metadata.get("architecture"):
            item["architecture"] = metadata["architecture"]
        quant = metadata.get("quantization")
        if isinstance(quant, dict):
            item["quantization"] = {key: quant[key] for key in
                ("label", "bits", "method", "group_size", "file_type") if key in quant}
        result["models"].append(item)
    for row in bounded(routes, "routes"):
        result["routes"].append({"id": row["provider"] + "/" + row["model"],
            **{key: row.get(key) for key in ("server_id", "port", "engine")}})
    for alias in bounded(sorted(profiles), "profiles"):
        row = profiles[alias]
        prefix = "profiles." + alias + "."
        item = {"engine": configs.get(alias, {}).get("engine"), "selected": row.get("selected"),
                "match": row.get("match"),
                "issues": bounded(row.get("issues", []), prefix + "issues"),
                "missing": bounded(row.get("missing", []), prefix + "missing"),
                "candidates": bounded(row.get("candidates", []), prefix + "candidates", CHOICE_LIMIT),
                "routes": bounded(row.get("routes", []), prefix + "routes", CHOICE_LIMIT)}
        result["profiles"][alias] = item
    return result
