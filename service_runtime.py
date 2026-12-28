"""Run one configured inference service in the foreground with owned cleanup."""
from __future__ import annotations

import contextlib
import copy
import math
import os
from pathlib import Path
import signal
import subprocess
import sys

import installer
import metal
import omlx_installation
import service_inventory
import setup_validation


_ENGINES = {"unsloth", "omlx", "dwarfstar"}


class _SelectionCancelled(ValueError):
    """The operator left the menu without choosing a service."""


def add_command(modes):
    parser = modes.add_parser("serve", help="Run a configured server in this terminal; Ctrl+C stops its process group")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("service", nargs="?", help="unsloth, omlx, ds/dwarfstar, splash through oMLX, or a profile name. "
                        "Omit to choose a saved profile in the terminal.")
    choice.add_argument("--list", action="store_true",
                        help="Show profiles and setup guidance for other detected engines without starting a server")
    parser.add_argument("--config", type=Path, default=installer.config_path(), help="Saved mac.json configuration")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def _uses_splash(profile):
    """Use oMLX's persisted model choice, never infer Splash from a name."""
    if profile.get("engine") != "omlx" or not _text(profile.get("model")):
        return False
    base = omlx_installation.base_path(Path.home())
    override = os.environ.get("OMLX_BASE_PATH")
    if override:
        if not Path(override).is_absolute():
            return False
        base = Path(override)
    argv = profile.get("start")
    if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv):
        return False
    option = setup_validation._option(argv[1:], {"--base-path"})
    if option is not None:
        if not Path(option).is_absolute():
            return False
        base = Path(option)
    try:
        data = setup_validation._read(base / "model_settings.json")
        row = data.get("models", {}).get(profile["model"])
        return isinstance(row, dict) and row.get("external_engine") == "splash"
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return False


def _configured(cfg):
    profiles = cfg.get("profiles", {})
    if not isinstance(profiles, dict) or len(profiles) > 128:
        raise ValueError("Expected at most 128 configured profiles")
    return {name: p for name, p in profiles.items()
            if _text(name) and isinstance(p, dict) and _text(p.get("engine")) and p["engine"] in _ENGINES}


def _show_guidance(config, cfg, profiles, stream, *, requested=None):
    configured = {p["engine"] for p in profiles.values()}
    try:
        if any(_uses_splash(p) for p in profiles.values()):
            configured.add("splash")
        for line in service_inventory.guidance(config, cfg, configured, requested=requested):
            print(line, file=stream)
    except (OSError, ValueError, RuntimeError):
        # A failed optional lookup must not prevent selection of a saved service.
        print("Additional engine information unavailable. Check smoa inventory --json.", file=stream)


def _show_profiles(profiles, stream):
    names = sorted(profiles)
    if not names:
        print("No configured profiles. Run smoa prepare-setup from your project.", file=stream)
    for index, name in enumerate(names, 1):
        profile = profiles[name]
        model = profile.get("model")
        print(f"  {index}) {name} ({profile['engine']}, {model if _text(model) else 'model unresolved'})",
              file=stream)
    return names


def select_profile(cfg, requested, *, interactive, config=None):
    profiles = _configured(cfg)
    # An explicit profile name wins, including names that resemble an engine.
    if requested in profiles:
        return requested, copy.deepcopy(profiles[requested])
    engine = "dwarfstar" if requested == "ds" else requested
    if engine == "splash":
        usable = {name: p for name, p in profiles.items() if _uses_splash(p)}
        if not usable:
            raise ValueError("No configured oMLX model selects Splash. Select Splash in that model's oMLX "
                             "settings, or use 'smoa serve omlx'. Standalone Splash is not a configured SMoA runtime.")
    else:
        usable = {name: p for name, p in profiles.items() if engine is None or p["engine"] == engine}
    if not usable:
        if config is not None:
            _show_guidance(config, cfg, profiles, sys.stderr, requested=engine)
        if engine is not None and engine not in _ENGINES:
            raise ValueError("Unknown service or profile; use unsloth, omlx, ds/dwarfstar, splash, or a saved profile name")
        raise ValueError("No matching configured service. Run smoa prepare-setup from your project.")
    if len(usable) == 1 and (requested is not None or not interactive):
        name = next(iter(usable))
        return name, copy.deepcopy(usable[name])
    if not interactive:
        raise ValueError("Several configured profiles match; pass the exact profile name to 'smoa serve'")
    print("Choose the configured service/model to start:", file=sys.stderr)
    names = _show_profiles(usable, sys.stderr)
    if config is not None and requested is None:
        _show_guidance(config, cfg, usable, sys.stderr)
    print("Number or profile name (Enter cancels) > ", end="", file=sys.stderr, flush=True)
    try:
        answer = input().strip()
    except EOFError:
        print(file=sys.stderr)
        answer = ""
    if not answer:
        raise _SelectionCancelled("Service selection cancelled. No server was started.")
    if answer in usable:
        selected = answer
    elif answer.isascii() and answer.isdecimal() and 1 <= int(answer) <= len(names):
        selected = names[int(answer) - 1]
    else:
        raise ValueError("Invalid service selection. No server was started.")
    return selected, copy.deepcopy(usable[selected])


def validate_profile(profile):
    """Validate the selected launch only; serving needs no coding task or OpenCode."""
    if profile.get("engine") not in _ENGINES:
        raise ValueError("Unsupported configured service")
    argv = profile.get("start")
    if not isinstance(argv, list) or not argv or not all(_text(arg) for arg in argv):
        raise ValueError("The selected service needs a literal start argument list")
    if (setup_validation._has_secret_fields(profile)
            or any(arg.partition("=")[0].casefold() in setup_validation._SECRET_OPTIONS for arg in argv)):
        raise ValueError("Remove saved secret values or credential arguments; use a Keychain or provider reference")
    if not setup_validation._executable(argv[0]):
        raise ValueError("The configured server executable is unavailable; check its absolute path and any mounted volume")
    if profile.get("cwd") is not None and not setup_validation._directory(profile["cwd"]):
        raise ValueError("The configured service working directory must be an existing absolute directory")
    if type(profile.get("port")) is not int or not 1024 <= profile["port"] <= 65535 or not _text(profile.get("model")):
        raise ValueError("The selected service needs a valid local port and model ID")
    host = setup_validation._option(argv[1:], {"--host", "-H"})
    port = setup_validation._option(argv[1:], {"--port", "-p"})
    if host not in {"localhost", "127.0.0.1"} or port != str(profile["port"]):
        raise ValueError("The configured server must bind explicitly to localhost and its selected port")
    metal.validate_profile(profile)
    engine = profile["engine"]
    if engine == "omlx":
        if len(argv) < 2 or argv[1] != "serve" or "--headless" not in argv:
            raise ValueError("Use the configured headless oMLX serve command")
        if not omlx_installation.inspect_cli(Path(argv[0]), Path.home())["available"]:
            raise ValueError("The configured oMLX CLI or its mounted target is unavailable")
        weights = setup_validation._option(argv[1:], {"--model-dir"})
        valid_weights = setup_validation._directory(weights)
        profile["omlx_check_residency"] = True
    elif engine == "unsloth":
        if len(argv) < 2 or argv[1] != "studio":
            raise ValueError("Use the configured Unsloth Studio command")
        weights = profile.get("studio_model_path")
        valid_weights = setup_validation._absolute(weights) and Path(weights).exists()
    else:
        if Path(argv[0]).name in {"ds4", "ds4-agent"} or "--metal" not in argv:
            raise ValueError("Use the configured DwarfStar ds4-server with Metal support")
        weights = setup_validation._option(argv[1:], {"-m", "--model"})
        valid_weights = setup_validation._absolute(weights) and Path(weights).is_file()
    if not valid_weights:
        raise ValueError("The selected service's configured model path is unavailable")
    return profile


def _timeout(cfg, field, default, upper):
    value = cfg.get(field, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= upper:
        raise ValueError(f"{field} must be a positive number no greater than {upper}")
    return value


class _Interrupted(KeyboardInterrupt):
    def __init__(self, signum):
        self.signum = signum


@contextlib.contextmanager
def _signals(handler):
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for sig in previous:
            signal.signal(sig, handler)
        yield
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


@contextlib.contextmanager
def _coordinator():
    import fcntl
    directory = Path.home() / ".cache/smoa"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "coordinator.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another SMoA run or foreground service is already active") from None
        yield


def _interrupted(signum, frame):
    raise _Interrupted(signum)


def main(args, runtime):
    import runtime_auth
    config = Path(args.config).expanduser().absolute()
    try:
        cfg = setup_validation._read(config)
    except FileNotFoundError:
        cfg = {}
    except (OSError, ValueError, TypeError, RecursionError):
        raise ValueError("Cannot read the saved mac.json configuration; complete setup first") from None
    if getattr(args, "list", False):
        profiles = _configured(cfg)
        if profiles:
            print("Configured profiles")
        _show_profiles(profiles, sys.stdout)
        _show_guidance(config, cfg, profiles, sys.stdout)
        return 0
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    try:
        alias, selected = select_profile(cfg, args.service, interactive=interactive, config=config)
    except _SelectionCancelled as exc:
        print(exc, file=sys.stderr)
        return 0
    original = copy.deepcopy(selected)
    validate_profile(selected)
    metal.require_host()
    load_timeout = _timeout(cfg, "load_timeout", 600, 3600)
    stop_timeout = _timeout(cfg, "stop_timeout", 20, 120)
    if runtime.occupied(selected["port"]):
        selected = runtime_auth.prepare(selected, config=config, interactive=interactive, active=True)
        runtime.check_models(selected, runtime.api(selected, "/v1/models", 3), False)
        runtime_auth.persist(config, alias, original, selected)
        print(f"{alias} is already active on port {selected['port']}; the existing process remains under its original owner.")
        return 0
    selected = runtime_auth.prepare(selected, config=config, interactive=interactive, active=False)
    environment = dict(os.environ)
    if selected.get("key_env"):
        if selected.get("auth_default"):
            environment.pop(selected["key_env"], None)
        else:
            environment[selected["key_env"]] = runtime.profile_key(selected)
    proc = None
    try:
        with _coordinator(), _signals(_interrupted):
            if runtime.occupied(selected["port"]):
                raise RuntimeError("The selected port became occupied; no second server was started")
            try:
                proc = subprocess.Popen(selected["start"], cwd=selected.get("cwd", str(config.parent)),
                                        stdin=subprocess.DEVNULL, start_new_session=True, env=environment)
                print(f"Started {alias} ({selected['engine']}) on port {selected['port']}; PID {proc.pid}.", flush=True)
                try:
                    runtime.activate(selected, proc, load_timeout)
                except RuntimeError as error:
                    if not str(error).endswith((" returned HTTP 401", " returned HTTP 403")):
                        raise
                    selected = runtime_auth.prepare(selected, config=config, interactive=interactive, active=True)
                    runtime.activate(selected, proc, load_timeout)
                runtime_auth.persist(config, alias, original, selected)
                print("Service ready. Ctrl+C stops this command and its server process group.", flush=True)
                status = proc.wait()
                return status if status >= 0 else 128 - status
            finally:
                if proc is not None:
                    # A second interrupt must not abandon the owned children.
                    with _signals(signal.SIG_IGN):
                        runtime.stop(proc, stop_timeout)
                        proc.wait(timeout=3)
                    print(f"Stopped server PID {proc.pid}.", flush=True)
    except _Interrupted as error:
        return 128 + error.signum
    except KeyboardInterrupt:
        return 130
