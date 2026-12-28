"""Explicit per-user Filegnos bootstrap and opt-in recovery of incompatible state."""
from contextlib import closing
import json
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import time


_HERE = Path(__file__).resolve().parent
_REVISION = "b90afafa4533eac6d68171648274cba5cffe145f77f71f7ade14eb8b9af72d0c"
# Filegnos records the SQLite and extractor versions independently of its socket API.
_INDEX_SCHEMA = 1
_EXTRACTOR_VERSION = "3"
_SOURCE = (f"https://github.com/chirale/filegnos/archive/{_REVISION}.zip"
           "#sha256=c96ea9f037b76fff43d24b875c1d78068c902d5ed87882bcc489f4892f85ef3f")


class _Mismatch(RuntimeError):
    """The client, service or index cannot be safely reused."""


class _Unavailable(_Mismatch):
    """A newly bound endpoint might not be listening yet."""


def managed_python():
    """Keep the virtual environment path, even if python is a symlink."""
    root = Path.home().absolute() / ".local" / "share" / "smoa" / "filegnos-venv"
    return root / "bin/python"


def _tool_python():
    """Support a standalone Filegnos installed with pipx, uv or another venv."""
    command = shutil.which("filegnos")
    if not command or not Path(command).is_absolute():
        return None
    try:
        # Follow a console-script link, keeping its venv's own Python symlink.
        folder = Path(command).resolve(strict=True).parent
        python = folder / "python"
        if (python != Path(sys.executable).absolute() and (folder.parent / "pyvenv.cfg").is_file()
                and python.is_file() and has_client(python)):
            return python
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        pass
    return None


def existing_interpreter():
    """Find a previously provisioned client without installing or starting anything."""
    try:
        from filegnos.ipc import request  # noqa: F401
    except ImportError:
        python = managed_python()
        root = python.parent.parent
        if (Path(sys.executable).absolute() != python and not root.is_symlink()
                and (root / "pyvenv.cfg").is_file() and python.is_file()):
            return python
        return _tool_python()
    return None


def launcher_python_available():
    """Some Python distributions ship venv and ensurepip separately."""
    if sys.version_info < (3, 11):
        return False
    if find_spec("venv") and find_spec("ensurepip"):
        return True
    return bool(find_spec("filegnos") or existing_interpreter())


def _run(python, *args, timeout=10):
    # Match the import directory of smoa.py, never the project being inspected.
    return subprocess.run([str(python), "-B", *args], cwd=_HERE,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


def has_client(python):
    """Test the interpreter that will run discovery, including user installs."""
    return _run(python, "-c", "from filegnos.ipc import request").returncode == 0


def _check_writer(python, *, managed=False):
    """Opening an index with a different extractor can discard derived metadata."""
    probe = ("import filegnos, sys\nfrom pathlib import Path\nfrom filegnos.semantic import VERSION\n"
             f"if str(VERSION) != {_EXTRACTOR_VERSION!r}: sys.exit(1)\n")
    if managed:
        probe += "if not Path(filegnos.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()): sys.exit(1)\n"
    if _run(python, "-c", probe).returncode:
        if managed:
            raise RuntimeError("Cannot verify the newly installed Filegnos client. Check for a PYTHONPATH override.")
        raise _Mismatch("The selected Filegnos client does not match the index extractor version.")


def _client(*, fresh=False):
    current = Path(sys.executable).absolute()
    if not fresh:
        if has_client(current):
            return current, False
        tool = _tool_python()
        if tool is not None:
            return tool, False
    python = managed_python()
    root = python.parent.parent
    if os.path.lexists(root):
        if fresh:
            raise RuntimeError("The managed environment path is occupied. Nothing was replaced.")
        if (not root.is_symlink() and (root / "pyvenv.cfg").is_file()
                and python.is_file() and has_client(python)):
            return python, False
        raise _Mismatch(f"Check the incomplete or unexpected SMoA environment at {root}. Nothing was replaced.")
    if _run(current, "-I", "-m", "venv", str(root), timeout=120).returncode:
        raise RuntimeError(f"Could not create {root}. Check write access and Python's venv/ensurepip support.")
    install = _run(python, "-I", "-m", "pip", "--isolated", "--require-virtualenv",
                   "--disable-pip-version-check", "--no-input", "install", "--no-deps",
                   _SOURCE, timeout=240)
    if install.returncode or not has_client(python):
        raise RuntimeError(f"Could not install Filegnos in {root}. Check pip access to GitHub and "
                           "the build dependencies, or put a trusted Filegnos checkout on PYTHONPATH and retry.")
    if fresh:
        _check_writer(python, managed=True)
    return python, True


def _request(python, method, deadline):
    query = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}
    try:
        response = _run(python, "-m", "filegnos", "request", json.dumps(query),
                        timeout=max(.01, deadline - time.monotonic()))
    except subprocess.TimeoutExpired as exc:
        raise _Mismatch(f"Filegnos {method} timed out. The endpoint could not be verified.") from exc
    if response.returncode:
        raise _Unavailable(f"Filegnos {method} failed. Check the user service and socket permissions.")
    try:
        reply = json.loads(response.stdout)
    except (ValueError, RecursionError):
        reply = None
    if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0" or reply.get("id") != 1
            or "error" in reply or not isinstance(reply.get("result"), dict)):
        raise _Mismatch(f"Invalid Filegnos {method} response. Check the running service.")
    return reply["result"]


def _start(python):
    return subprocess.Popen([str(python), "-B", "-m", "filegnos", "serve", "--enrich-batch", "0"],
                            cwd=_HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, start_new_session=True)


def _check_offline_index():
    """Check a stopped default index before Filegnos can initialize or migrate it."""
    state = Path.home() / ".filegnos"
    run = state / "run"
    if state.is_symlink() or run.is_symlink():
        raise RuntimeError("Filegnos requires direct state and socket directories.")
    if os.path.lexists(run / "index.sock"):
        # A live service may use a custom database. Ask it for the schema instead.
        return
    if os.path.lexists(run / "index.sock.dgram"):
        raise _Mismatch("Filegnos has a datagram endpoint without its stream socket.")
    database = state / "index.sqlite"
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(state / (database.name + suffix)):
            raise _Mismatch("Filegnos has SQLite sidecars without a running stream endpoint.")
    if not os.path.lexists(database):
        return
    info = database.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise RuntimeError("Filegnos requires a regular index file without links.")
    try:
        with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version != _INDEX_SCHEMA or not {"roots", "nodes", "edges", "settings"} <= tables:
                raise _Mismatch("The Filegnos SQLite schema is unknown or incompatible.")
            extractor = db.execute("SELECT value FROM settings WHERE key='extractor_version'").fetchone()
            if extractor != (_EXTRACTOR_VERSION,):
                raise _Mismatch("The Filegnos index extractor version is unknown or incompatible.")
    except sqlite3.Error as exc:
        raise _Mismatch("The Filegnos SQLite schema could not be verified.") from exc


def _service(python, *, fresh=False):
    endpoint = Path.home() / ".filegnos" / "run" / "index.sock"
    deadline = time.monotonic() + 15
    try:
        endpoint.lstat()  # A stale socket or broken link must never trigger replacement.
    except FileNotFoundError:
        if os.path.lexists(endpoint.parent.parent / "index.sqlite"):
            _check_writer(python)
        child = _start(python)
        service = "started"
        while True:
            if os.path.lexists(endpoint):
                try:
                    capabilities = _request(python, "capabilities", deadline)
                    break
                except _Unavailable:
                    pass  # The socket is visible between bind() and listen().
            if child.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError(f"Filegnos did not open {endpoint} for requests. Check permissions and run "
                                   "'python -m filegnos serve --enrich-batch 0' in the foreground for details.")
            time.sleep(.1)
    else:
        if fresh:
            raise RuntimeError("A Filegnos endpoint appeared during the reinstall. Check the running service.")
        service = "reused"
        capabilities = _request(python, "capabilities", deadline)
    if type(capabilities.get("api_version")) is not int or capabilities["api_version"] != 1:
        raise _Mismatch("SMoA needs Filegnos API v1. Check the existing service before retrying.")
    datagram = os.path.lexists(endpoint.with_suffix(".sock.dgram"))
    transports = capabilities.get("transports", {})
    if not isinstance(transports, dict) or transports.get("datagram", False) is not datagram:
        raise _Mismatch("The Filegnos datagram endpoint disagrees with the running service.")
    status = _request(python, "status", deadline)
    roots = status.get("roots")
    if not isinstance(roots, list):
        raise _Mismatch("Filegnos status did not return an index root list. Check the running service.")
    if type(status.get("schema_version")) is not int or status["schema_version"] != _INDEX_SCHEMA:
        raise _Mismatch("Filegnos did not report the expected index schema v1.")
    if fresh and roots:
        raise RuntimeError("The replacement Filegnos index is unexpectedly populated. Check the running service.")
    return service, len(roots)


def _display(path):
    text = str(path)
    return text if text.isprintable() else ascii(text)


def _reinstall(reason):
    # The standalone launcher also runs this file with -P before importing SMoA.
    import filegnos_recovery

    venv = managed_python().parent.parent
    print(f"Filegnos cannot be reused. {reason}", file=sys.stderr)
    print("A clean reinstall moves the following items, if present, into a new private backup.",
          "The default index is shared by this account. Its replacement will be empty.",
          "Custom databases, external Python installations and SMoA profiles stay in place.",
          sep="\n", file=sys.stderr)
    paths = filegnos_recovery.paths(venv)
    for path in paths:
        print("  " + _display(path), file=sys.stderr)
    print("Stop Filegnos and all index writers first. To back up these items and reinstall "
          "Filegnos, type REINSTALL. Press Enter to cancel. > ", end="", file=sys.stderr, flush=True)
    try:
        approved = input().strip() == "REINSTALL"
    except (EOFError, KeyboardInterrupt):
        approved = False
    if not approved:
        raise RuntimeError("Filegnos recovery cancelled. No items were archived.") from None
    backup = filegnos_recovery.archive(venv)
    print("Filegnos backup saved at", _display(backup), file=sys.stderr)
    print("To undo, stop Filegnos and move the new state aside. Restore the database and "
          "sidecars together and the old environment to their original paths under your home. "
          "Let the service recreate its sockets.", file=sys.stderr)
    python, installed = _client(fresh=True)
    if any(os.path.lexists(path) for path in paths if path != venv):
        raise RuntimeError("Filegnos state reappeared during installation. Check the backup and active paths.")
    service, count = _service(python, fresh=True)
    return {"python": str(python), "installed": installed, "service": service,
            "indexed_roots": count, "backup": str(backup)}


def prepare(*, interactive=False):
    """Only explicit preparation may install a client or start a service. Never scan."""
    try:
        try:
            _check_offline_index()
            python, installed = _client()
            service, count = _service(python)
        except _Mismatch as exc:
            if not interactive or sys.stdin is None or not sys.stdin.isatty():
                raise
            return _reinstall(exc)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Filegnos preparation timed out. Check Python, network access if installing, "
                           "and the local service before retrying.") from exc
    except OSError as exc:
        raise RuntimeError(f"Cannot prepare Filegnos. Check Python and user directory permissions. {exc}") from exc
    return {"python": str(python), "installed": installed, "service": service, "indexed_roots": count}


def installation_prompt():
    """Identify the exact Python environment without copying user arguments."""
    prefix = [sys.executable, "-B", str(_HERE / "smoa.py")]
    return """Install Filegnos for SMoA on this computer using the official project
https://github.com/chirale/filegnos. Run this argument list without a shell:
""" + json.dumps([*prefix, "filegnos-prepare"]) + """

This reuses the client or installs it in a per-user environment and starts
the local service only if needed. Leave existing checkouts, sockets and
indexes intact. Never request administrator privileges. If preparation
fails, report the error and stop. Use the returned "python" for every
subsequent SMoA and Filegnos command, including the check below.

Reuse the existing index for engine and model discovery before proposing
new scans. Scan only model directories I approve and ask separately before
indexing application directories. Enrichment can process pending files
across the entire database. Confirm its scope with me first.

Verify the connection with this argument list, replacing the first element
with the returned "python". Then resume the original SMoA workflow.
""" + json.dumps([*prefix, "filegnos-check"])


def show_prompt(error):
    """Keep the CLI's stdout and piped input available for machine use."""
    prompt = installation_prompt()
    print(f"SMoA requires Filegnos. {error}", file=sys.stderr)
    print("Paste this installation prompt into your preferred AI agent.", file=sys.stderr)
    print("--- BEGIN FILEGNOS SETUP PROMPT ---\n" + prompt +
          "\n--- END FILEGNOS SETUP PROMPT ---", file=sys.stderr)
    from launcher_setup import ask_copy

    ask_copy(prompt)


if __name__ == "__main__":
    if sys.argv[1:] != ["--launcher-python"] or not launcher_python_available():
        raise SystemExit(1)
    print(sys.executable)
