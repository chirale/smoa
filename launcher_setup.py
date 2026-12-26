"""One assistant handoff, or fresh validation and a terminal technical card."""
from __future__ import annotations

import os
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import unicodedata

import calibration
import role_selection
import setup_prompt
import setup_validation


def absolute(path):
    # Do not resolve symlinks: validation/publication must see the actual target.
    return Path(path).expanduser().absolute()


def report_path(config):
    return Path(config).with_name(Path(config).stem + ".discovery.json")


def copy_prompt(prompt):
    """Copy only the executable prompt, never surrounding terminal messages."""
    executable = shutil.which("pbcopy")
    if not executable:
        return False
    try:
        subprocess.run([executable], input=prompt, text=True, encoding="utf-8",
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={**os.environ, "LC_CTYPE": "en_US.UTF-8"},
                       timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def handoff(target, repo, launcher):
    """No discovery, scaffold or configuration writes happen in this process."""
    target, repo, launcher = map(absolute, (target, repo, launcher))
    prompt = setup_prompt.render(
        source=Path(__file__).resolve().with_name("smoa.py"),
        interpreter=sys.executable, repo=repo, target=target,
        launcher=launcher, working_directory=Path.cwd(),
        path_dirs=list(dict.fromkeys(str(absolute(path or ".")) for path in os.get_exec_path())))
    copied = copy_prompt(prompt)
    print("Setup prompt copied to the clipboard. Paste it into your preferred assistant."
          if copied else "Clipboard unavailable: copy the setup prompt below into your preferred assistant.")
    print("--- BEGIN SMOA SETUP PROMPT ---\n" + prompt + "\n--- END SMOA SETUP PROMPT ---")
    print("After the assistant saves the validated configuration, rerun:")
    print(shlex.join(["zsh", str(launcher), str(target)]))


def _text(value):
    if value is None or value == "":
        return "unknown"
    # Paths and model names are data, including on an ANSI-capable terminal.
    return "".join(char if not unicodedata.category(char).startswith("C") else " "
                   for char in str(value))


def _size(value):
    if type(value) not in (int, float) or value <= 0:
        return "unknown"
    return f"{value / 1024 ** 3:.1f} GiB"


def technical_card(cfg, report, config):
    host = calibration.machine()
    lines = ["", "SMoA — machine and inference configuration",
             f"Configuration: {_text(config)}",
             f"Machine: {_text(host.get('hardware_model'))} | {_text(host.get('processor'))}",
             f"System: {_text(host.get('system'))} {_text(host.get('release'))} | {_text(host.get('machine'))}",
             f"Memory: {_size(host.get('memory_bytes'))} | CPU cores: {_text(host.get('cpu_cores'))} | GPU cores: {_text(host.get('gpu_cores'))}",
             "Backend: Metal (configured; runtime verification occurs during calibration)",
             f"Project: {_text(cfg.get('repository'))}", "", "Models and inference engines:"]
    proposal = role_selection.propose(cfg, {"profiles": [], "evidence_usable": False})
    recorded = report.get("profiles", {})
    models = report.get("models", [])
    for alias, profile in cfg["profiles"].items():
        selected = recorded.get(alias, {}).get("selected")
        weights = next((row for row in models if isinstance(row, dict) and row.get("path") == selected), {})
        metadata = weights.get("metadata") if isinstance(weights.get("metadata"), dict) else {}
        quant = metadata.get("quantization") if isinstance(metadata.get("quantization"), dict) else {}
        quantization = quant.get("label") or (f"{quant['bits']}-bit" if quant.get("bits") else quant.get("method"))
        context = proposal["candidates"][alias]["context_tokens"]
        assigned = [phase for phase, name in cfg.get("sequence", {}).items() if name == alias]
        lines += [f"  {_text(alias)} | {_text(profile.get('engine'))} | {_text(profile.get('model'))}",
                  f"    Executable: {_text(profile['start'][0])}",
                  f"    OpenCode: {_text(profile.get('opencode_bin'))}",
                  f"    Route: {_text(profile.get('opencode_model'))} | Port: {_text(profile.get('port'))} | Context: {_text(context)} tokens",
                  f"    Weights: {_text(selected)} | Recorded size: {_size(weights.get('bytes'))}",
                  f"    Format: {_text(weights.get('format'))} | Architecture: {_text(metadata.get('architecture'))} | Quantization: {_text(quantization)}",
                  "    I/P/M: " + ("saved assignments " + ", ".join(assigned)
                                   if assigned else "candidate for Investigation / Plan / Make; to calibrate")]
    lines += ["", "I = Investigation | P = Plan | M = Make",
              "Role proposals are provisional until measured and confirmed. Calibration compares the candidates; no roles were changed.",
              "Static validation passed. No inference services or project checks were started."]
    for warning in report.get("warnings", []):
        # Discovery warnings are not required for validity and may be arbitrary.
        if isinstance(warning, str):
            lines.append("Note: " + _text(warning))
    return "\n".join(lines)


def check(config, *, report=None, quiet=False):
    config = absolute(config)
    cfg, details, result = setup_validation.load_and_validate(
        config, absolute(report) if report is not None else report_path(config))
    if quiet:
        return 0 if result["valid"] else 1
    if result["valid"]:
        print(technical_card(cfg, details, config))
        for warning in result["warnings"]:
            print("Note: " + _text(warning.get("message")))
        return 0
    print(f"Configuration needs completion or repair. SMoA diagnostic code: {result['diagnostic_code']}")
    for finding in result["findings"]:
        print(f"  {finding['field']}: {finding['action']}")
    return 1


def add_commands(modes):
    modes.add_parser("machine-info", help="Print local hardware metadata as JSON without starting inference")
    prompt = modes.add_parser("setup-prompt", help="Print and copy an executable assistant setup prompt without scanning")
    prompt.add_argument("--out", type=Path, required=True)
    prompt.add_argument("--repo", type=Path, default=Path.cwd())
    prompt.add_argument("--launcher", type=Path, required=True, help="Path of the actual zsh launcher to rerun")
    check_parser = modes.add_parser("launcher-check", help="Validate saved setup and show its machine/model card without inference")
    check_parser.add_argument("config", type=Path)
    check_parser.add_argument("--quiet", action="store_true", help="Return validity only, without collecting hardware details")
    reports = check_parser.add_mutually_exclusive_group()
    reports.add_argument("--report", type=Path)
    reports.add_argument("--report-for", type=Path, help="Use the discovery report belonging to this source configuration")


def main(args):
    if args.mode == "machine-info":
        print(json.dumps(calibration.machine(), ensure_ascii=False))
        return 0
    if args.mode == "setup-prompt":
        handoff(args.out, args.repo, args.launcher)
        return 0
    report = report_path(args.report_for) if args.report_for is not None else args.report
    return check(args.config, report=report, quiet=args.quiet)
