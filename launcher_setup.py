"""One assistant handoff, or fresh validation and a terminal technical card."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata

import ai_inventory
import calibration
import filegnos_setup
import installer
import setup_prompt
import setup_validation
import system_card
import system_card_html


def absolute(path):
    # Do not resolve symlinks: validation/publication must see the actual target.
    return Path(path).expanduser().absolute()


def report_path(config):
    return Path(config).with_name(Path(config).stem + ".discovery.json")


def copy_prompt(prompt):
    """Copy only the executable prompt, never surrounding terminal messages."""
    commands = [("pbcopy",)]
    if os.environ.get("WAYLAND_DISPLAY"):
        commands.append(("wl-copy",))
    if os.environ.get("DISPLAY"):
        commands.extend([("xclip", "-selection", "clipboard"), ("xsel", "--clipboard", "--input")])
    for name, *args in commands:
        executable = shutil.which(name)
        if executable:
            break
    else:
        return False
    try:
        subprocess.run([executable, *args], input=prompt, text=True, encoding="utf-8",
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={**os.environ, "LC_CTYPE": "en_US.UTF-8"} if name == "pbcopy" else None,
                       timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def ask_copy(prompt) -> bool:
    """Return whether the prompt was copied, without consuming piped input."""
    question = "Do you want to copy the prompt to the clipboard? Press c to copy or n to skip."
    if sys.stdin is None or not sys.stdin.isatty():
        print(question + " (skipped without a terminal)", file=sys.stderr)
        return False
    try:
        for _ in range(2):
            print(question + " > ", end="", file=sys.stderr, flush=True)
            choice = input().strip().lower()
            if choice in ("n", ""):
                return False
            if choice == "c":
                copied = copy_prompt(prompt)
                print("Prompt copied to the clipboard." if copied else
                      "Clipboard unavailable. Copy the prompt above manually.", file=sys.stderr)
                return copied
        print("Skipped clipboard copy.", file=sys.stderr)
    except (EOFError, KeyboardInterrupt, OSError):
        print(file=sys.stderr)
    return False


def check_cli(*, inventory_only, ask=False):
    """Explain local conflicts outside the assistant prompt. Never change the CLI."""
    state = installer.inspect_installation()
    if state.status in {"absent", "current"}:
        return True
    print("SMoA CLI: " + _text(state.reason), file=sys.stderr)
    command = None
    if state.can_archive and (state.status == "damaged" or (state.status == "legacy" and not inventory_only)):
        command = installer.uninstall_command()
        if command and _text(command) != command:
            command = None
    if inventory_only:
        print("Inventory runs from this source and leaves the CLI unchanged.", file=sys.stderr)
        if command:
            print(f"Optional CLI recovery preview:\n  {command} --dry-run", file=sys.stderr)
        return True
    if state.status == "update":
        print("Use the install command from this source to update the CLI.", file=sys.stderr)
        return True
    if command:
        print("Preview a reversible uninstall before continuing:\n"
              f"  {command} --dry-run\n"
              "To archive the CLI, run the same command without --dry-run, then restart setup. "
              "Your profile and Filegnos index stay in place.", file=sys.stderr)
    else:
        print("Check the installed files manually. Setup leaves them unchanged.", file=sys.stderr)
    if not ask or sys.stdin is None or not sys.stdin.isatty():
        return True
    print("Continue setup from this source and leave the installed CLI unchanged? [y/N] > ",
          end="", file=sys.stderr, flush=True)
    try:
        answer = input().strip().casefold()
    except (EOFError, KeyboardInterrupt, OSError):
        print(file=sys.stderr)
        return False
    return answer in {"y", "yes", "s", "si", "sì"}


def prepare(args):
    """Run after the launcher's opt-in. Continue in the actual client environment."""
    if not check_cli(inventory_only=not ai_inventory.host()["runtime_supported"], ask=True):
        print("Setup stopped before Filegnos preparation.", file=sys.stderr)
        return 0
    state = filegnos_setup.prepare(interactive=True)
    print(f"Filegnos client {'installed' if state['installed'] else 'available'}, "
          f"service {state['service']}.", flush=True)
    if Path(state["python"]) != Path(sys.executable):
        argv = [state["python"], "-B", str(Path(__file__).with_name("smoa.py")), "setup-prompt",
                "--cli-checked", "--show-inventory", "--out", str(args.out), "--repo", str(args.repo),
                "--launcher", str(args.launcher)]
        code = subprocess.run(argv).returncode
        if code:
            raise SystemExit(code)
    else:
        handoff(args.out, args.repo, args.launcher, show_inventory=True, cli_checked=True)
    return 0


def handoff(target, repo, launcher, *, show_inventory=False, cli_checked=False):
    """Display the local inventory separately. Never copy its contents to the clipboard."""
    inventory_only = not ai_inventory.host()["runtime_supported"]
    if not cli_checked:
        check_cli(inventory_only=inventory_only)
    if show_inventory:
        ai_inventory.display(ai_inventory.collect(), limit=20)
    target, repo, launcher = map(absolute, (target, repo, launcher))
    prompt = setup_prompt.render(
        source=Path(__file__).resolve().with_name("smoa.py"),
        interpreter=sys.executable, repo=repo, target=target,
        inventory_only=inventory_only,
        pending_reinstall=not inventory_only and installer.pending_reinstall(),
        launcher=launcher, working_directory=Path.cwd(),
        path_dirs=list(dict.fromkeys(str(absolute(path or ".")) for path in os.get_exec_path())))
    print("Paste this prompt into your preferred assistant with local file and command access.")
    print("--- BEGIN SMOA SETUP PROMPT ---\n" + prompt + "\n--- END SMOA SETUP PROMPT ---", flush=True)
    if ask_copy(prompt):
        print("If the chat turns the prompt into an attachment, you can add a message like this "
              "in your own language before sending it.\n"
              '  "Please run the attached SMoA steps on this computer and ask for confirmation where indicated."',
              file=sys.stderr)


def _text(value):
    if value is None or value == "":
        return "unknown"
    # Paths and model names are data, including on an ANSI-capable terminal.
    return "".join(char if not unicodedata.category(char).startswith("C") else " "
                   for char in str(value))


_CARD_MARKER = b"<!-- Generated by SMoA: smoa-system-card-v1 -->\n"


def write_html_card(path, document, *, protected=()):
    """Publish a private snapshot; only replace a previous SMoA card."""
    path = absolute(path)
    if path.suffix.casefold() != ".html":
        raise ValueError("The card output must have an .html extension.")
    if path.is_symlink():
        raise ValueError("The card output must not be a symlink.")
    for source in protected:
        source = Path(source)
        if path.resolve() == source.resolve() or (path.exists() and source.exists() and os.path.samefile(path, source)):
            raise ValueError("The card output must not replace a configuration or report.")
    previous = None
    if os.path.lexists(path):
        previous = path.lstat()
        if not stat.S_ISREG(previous.st_mode):
            raise ValueError("The card output must be a regular file.")
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (previous.st_dev, previous.st_ino) or stream.read(len(_CARD_MARKER)) != _CARD_MARKER:
                raise ValueError("The output exists and is not a generated SMoA card. Choose another .html path.")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".smoa-card-", suffix=".tmp")
    temporary = Path(temporary)
    try:
        with os.fdopen(fd, "wb") as stream:
            if hasattr(os, "fchmod"):
                os.fchmod(stream.fileno(), 0o600)
            else:
                os.chmod(temporary, 0o600)
            stream.write(_CARD_MARKER + document.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if previous is None:
            os.link(temporary, path)
        else:
            current = path.lstat()
            if (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (
                    previous.st_dev, previous.st_ino, previous.st_size, previous.st_mtime_ns):
                raise ValueError("The card output changed during generation; retry with another path.")
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def technical_card(cfg, report, config):
    """Legacy entry point: saved information is not a fresh validation."""
    snapshot = system_card.build_snapshot(cfg, report,
        {"valid": False, "findings": [], "warnings": []},
        config_path=config, report_path=report_path(Path(config)),
        hardware=calibration.machine())
    return system_card.render_terminal(snapshot)


def check(config, *, report=None, quiet=False, details=False, inventory=False,
          json_output=False, html=None):
    if quiet and (details or inventory or json_output or html is not None):
        raise ValueError("--quiet cannot be combined with card display or export options.")
    config = absolute(config)
    report_file = absolute(report) if report is not None else report_path(config)
    cfg, report_data, result = setup_validation.load_and_validate(
        config, report_file, include_evidence=not quiet)
    if quiet:
        return 0 if result["valid"] else 1
    hardware = calibration.machine() if isinstance(cfg, dict) and isinstance(report_data, dict) else {}
    snapshot = system_card.build_snapshot(cfg, report_data, result, config_path=config,
        report_path=report_file, hardware=hardware)
    export_error = None
    saved = None
    if html is not None:
        try:
            saved = write_html_card(html, system_card_html.render_html(snapshot), protected=(config, report_file))
        except (OSError, ValueError, UnicodeError) as exc:
            export_error = _text(str(exc))
    if json_output:
        print(json.dumps(snapshot, ensure_ascii=False))
    else:
        print(system_card.render_terminal(snapshot, details=details, inventory=inventory,
              width=shutil.get_terminal_size((80, 24)).columns))
    if saved is not None:
        print("Offline system card: " + _text(saved), file=sys.stderr if json_output else sys.stdout)
    if export_error is not None:
        print("Could not save the system card: " + export_error, file=sys.stderr)
        return 2
    return 0 if result["valid"] else 1


def add_commands(modes):
    modes.add_parser("machine-info", help="Print local hardware metadata as JSON without starting inference")
    prepare_parser = modes.add_parser("prepare-setup", help="Prepare Filegnos, show indexed AI apps and models, then generate the prompt")
    prompt = modes.add_parser("setup-prompt", help="Print an assistant prompt and offer to copy it, even without Filegnos")
    prompt.add_argument("--show-inventory", action="store_true", help="Display indexed candidates before the prompt")
    prompt.add_argument("--cli-checked", action="store_true", help=argparse.SUPPRESS)
    for sub in (prepare_parser, prompt):
        sub.add_argument("--out", type=Path, default=Path.home() / ".config/smoa/mac.json")
        sub.add_argument("--repo", type=Path, default=Path.cwd())
        sub.add_argument("--launcher", type=Path, default=Path(__file__).with_name("smoa.py"),
                         help="Path of the setup script that prepared this session")
    check_parser = modes.add_parser("launcher-check", help="Validate saved setup and show its machine/model card without inference")
    check_parser.add_argument("config", type=Path)
    check_parser.add_argument("--quiet", action="store_true", help="Return validity only, without collecting hardware details")
    check_parser.add_argument("--details", action="store_true", help="Include paths, routes and metadata sources")
    check_parser.add_argument("--inventory", action="store_true", help="Also show unselected entries from the saved inventory")
    check_parser.add_argument("--json", action="store_true", help="Print the shared system-card snapshot as JSON")
    check_parser.add_argument("--html", type=Path, help="Save an offline interactive system card; refresh only existing SMoA cards")
    reports = check_parser.add_mutually_exclusive_group()
    reports.add_argument("--report", type=Path)
    reports.add_argument("--report-for", type=Path, help="Use the discovery report belonging to this source configuration")


def main(args):
    if args.mode == "machine-info":
        print(json.dumps(calibration.machine(), ensure_ascii=False))
        return 0
    if args.mode == "setup-prompt":
        handoff(args.out, args.repo, args.launcher, show_inventory=args.show_inventory, cli_checked=args.cli_checked)
        return 0
    report = report_path(args.report_for) if args.report_for is not None else args.report
    return check(args.config, report=report, quiet=args.quiet, details=args.details,
                 inventory=args.inventory, json_output=args.json, html=args.html)
