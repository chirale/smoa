"""Portable, static AI inventory. No profile, provider, credentials or shell required."""
import json
from pathlib import Path
import platform
import unicodedata

import engine_inventory
from filegnos_inventory import Filegnos
import model_inventory
import omlx_installation


def host():
    system = platform.system()
    machine = platform.machine().lower()
    return {"platform": "macos" if system == "Darwin" else system.lower(),
            "architecture": machine,
            "runtime_supported": system == "Darwin" and machine in ("arm64", "aarch64"),
            "runtime_verified": False}


def collect():
    index = Filegnos()
    with index.snapshot():
        engines = engine_inventory.scan(index)
        models = model_inventory.scan([], filegnos=index, automatic=True)
    for engine in engines:
        if engine["engine"] == "omlx" and engine["selectable"]:
            # An executable shim can refer to an unmounted volume.
            cli = omlx_installation.inspect_cli(engine["path"], Path.home())
            if not cli["available"]:
                engine.update(selectable=False, unavailable_reason=cli["reason"])
    engine_inventory.annotate_models(engines, models)
    return {"kind": "smoa-inventory-v1", **host(), "engines": engines, "models": models,
            "filegnos": index.report()}


def compact(report, limit=20):
    """Keep the preview bounded. Never include unrelated index paths."""
    result = dict(report)
    result["totals"] = {k: len(report[k]) for k in ("engines", "models")}
    result["omitted"] = {k: n - limit for k, n in result["totals"].items() if n > limit}
    result["engines"] = report["engines"][:limit]
    fields = ("path", "name", "format", "bytes", "complete", "selectable", "store", "role",
              "download_status", "missing_config", "format_candidates", "store_engine_present")
    result["models"] = []
    for row in report["models"][:limit]:
        item = {key: row[key] for key in fields if key in row}
        if row.get("metadata", {}).get("framework_claim") == "mlx":
            item["framework_claim"] = "mlx"
        result["models"].append(item)
    status = report["filegnos"]
    result["filegnos"] = {key: status[key] for key in ("checkpoint_count", "metadata_reused", "freshness")}
    result["filegnos"]["coverage_gaps"] = len(status["coverage_gaps"])
    return result


def _text(value):
    return "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(value))


def display(report, *, limit=None):
    state = report["filegnos"]
    print(f"SMoA inventory · {report['platform']} {report['architecture']} · "
          f"Filegnos: {state['checkpoint_count']} indexed roots")
    if state["checkpoint_count"] == 0:
        print("Index empty. Run prepare-setup --inventory-only --scan DIR for each application or model directory.")
    elif not report["engines"] or not report["models"]:
        print("No matches in one or more categories. Check which application and model directories are indexed.")
    if state["coverage_gaps"]:
        print(f"Partial coverage: {len(state['coverage_gaps'])} directories need attention. See inventory --json.")
    for key in ("engines", "models"):
        rows = report[key]
        print(f"{'Applications' if key == 'engines' else 'Models'} ({len(rows)})")
        for row in rows[:limit]:
            if key == "engines":
                detail = row["role"] if row["executable"] else "not executable"
                if row.get("unavailable_reason"):
                    detail += ", " + row["unavailable_reason"]
                if row.get("model_formats"):
                    detail += ", " + " / ".join(row["model_formats"])
                name = row["engine"]
            else:
                detail = row.get("store", row["format"])
                if row.get("metadata", {}).get("framework_claim") == "mlx":
                    detail += ", declares MLX"
                if row.get("missing_config"):
                    detail += ", missing config.json"
                elif row.get("download_status") == "incomplete" or row["complete"] is False:
                    detail += ", incomplete"
                elif row.get("selectable") is False:
                    detail += ", inventory only"
                if "store_engine_present" in row:
                    detail += ", CLI indexed" if row["store_engine_present"] else ", no indexed CLI"
                elif row.get("format_candidates"):
                    detail += ", format candidates: " + ", ".join(row["format_candidates"])
                name = row["name"]
            print(_text(f"  {name} [{detail}]  {row['path']}"))
        if limit is not None and len(rows) > limit:
            print(f"  {len(rows) - limit} more. Run inventory --json for all results.")
    print("Format matches alone cannot verify architecture, quantization or device support.")
    print("Index snapshot only. No inference was started or verified.")
    if not report["runtime_supported"]:
        print("Managed inference currently requires Apple Silicon and Metal.")


def add_command(modes):
    parser = modes.add_parser("inventory", help="List apps and model weights in the existing Filegnos index")
    parser.add_argument("--json", action="store_true", help="Print the inventory as JSON")
    parser.add_argument("--summary", action="store_true", help="Limit output to 20 applications and 20 models")


def main(args):
    report = collect()
    if args.json:
        print(json.dumps(compact(report) if args.summary else report))
    else:
        display(report, limit=20 if args.summary else None)
