"""Explicit per-user Filegnos bootstrap and non-mutating recovery prompt."""
import json
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


_HERE = Path(__file__).resolve().parent
_REVISION = "b90afafa4533eac6d68171648274cba5cffe145f77f71f7ade14eb8b9af72d0c"
_SOURCE = (f"https://github.com/chirale/filegnos/archive/{_REVISION}.zip"
           "#sha256=c96ea9f037b76fff43d24b875c1d78068c902d5ed87882bcc489f4892f85ef3f")
_WINDOWS = os.name == "nt"


class _Unavailable(RuntimeError):
    """A newly bound endpoint might not be listening yet."""


def managed_python():
    """Keep the virtual environment path, even if python is a symlink."""
    root = Path.home().absolute() / ".local" / "share" / "smoa" / "filegnos-venv"
    return root / ("Scripts/python.exe" if _WINDOWS else "bin/python")


def _tool_python():
    """Support a standalone Filegnos installed with pipx, uv or another venv."""
    command = shutil.which("filegnos")
    if not command or not Path(command).is_absolute():
        return None
    try:
        # Follow a console-script link, keeping its venv's own Python symlink.
        folder = Path(command).resolve(strict=True).parent
        python = folder / ("python.exe" if _WINDOWS else "python")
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


def _client():
    current = Path(sys.executable).absolute()
    if has_client(current):
        return current, False
    tool = _tool_python()
    if tool is not None:
        return tool, False
    python = managed_python()
    root = python.parent.parent
    if os.path.lexists(root):
        if root.is_symlink() or not (root / "pyvenv.cfg").is_file() or not python.is_file():
            raise RuntimeError(f"Check the incomplete or unexpected SMoA environment at {root}. "
                               "Nothing was replaced.")
        if has_client(python):
            return python, False
    else:
        if _run(current, "-I", "-m", "venv", str(root), timeout=120).returncode:
            raise RuntimeError(f"Could not create {root}. Check write access and Python's venv/ensurepip support.")
    install = _run(python, "-I", "-m", "pip", "--isolated", "--require-virtualenv",
                   "--disable-pip-version-check", "--no-input", "install", "--no-deps",
                   _SOURCE, timeout=240)
    if install.returncode or not has_client(python):
        raise RuntimeError(f"Could not install Filegnos in {root}. Check pip access to GitHub and "
                           "the build dependencies, or put a trusted Filegnos checkout on PYTHONPATH and retry.")
    return python, True


def _request(python, method, deadline):
    query = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}
    response = _run(python, "-m", "filegnos", "request", json.dumps(query),
                    timeout=max(.01, deadline - time.monotonic()))
    if response.returncode:
        raise _Unavailable(f"Filegnos {method} failed. Check the user service and socket permissions.")
    try:
        reply = json.loads(response.stdout)
    except (ValueError, RecursionError):
        reply = None
    if (not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0" or reply.get("id") != 1
            or "error" in reply or not isinstance(reply.get("result"), dict)):
        raise RuntimeError(f"Invalid Filegnos {method} response. Check the running service.")
    return reply["result"]


def _start(python):
    detach = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
              if _WINDOWS else {"start_new_session": True})
    return subprocess.Popen([str(python), "-B", "-m", "filegnos", "serve", "--enrich-batch", "0"],
                            cwd=_HERE, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, **detach)


def _service(python):
    endpoint = Path.home() / ".filegnos" / "run" / "index.sock"
    deadline = time.monotonic() + 15
    try:
        endpoint.lstat()  # A stale socket or broken link must never trigger replacement.
    except FileNotFoundError:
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
        service = "reused"
        capabilities = _request(python, "capabilities", deadline)
    if capabilities.get("api_version") != 1:
        raise RuntimeError("SMoA needs Filegnos API v1. Check the existing service before retrying.")
    roots = _request(python, "status", deadline).get("roots")
    if not isinstance(roots, list):
        raise RuntimeError("Filegnos status did not return an index root list. Check the running service.")
    return service, len(roots)


def prepare():
    """Only explicit preparation may install a client or start a service. Never scan."""
    try:
        python, installed = _client()
        service, count = _service(python)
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
    question = "Do you want to copy the prompt to the clipboard? Press c to copy or n to skip."
    if sys.stdin is None or not sys.stdin.isatty():
        print(question + " (skipped without a terminal)", file=sys.stderr)
        return
    try:
        for _ in range(2):
            print(question + " > ", end="", file=sys.stderr, flush=True)
            choice = input().strip().lower()
            if choice in ("n", ""):
                return
            if choice == "c":
                from launcher_setup import copy_prompt

                print("Prompt copied to the clipboard." if copy_prompt(prompt) else
                      "Clipboard unavailable. Copy the prompt above manually.", file=sys.stderr)
                return
        print("Skipped clipboard copy.", file=sys.stderr)
    except (EOFError, KeyboardInterrupt, OSError):
        print(file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1:] not in (["--launcher-python"], ["--launcher-python", "--json"]) or not launcher_python_available():
        raise SystemExit(1)
    # Windows PowerShell and piped Python output can use different code pages.
    print(json.dumps(sys.executable) if "--json" in sys.argv else sys.executable)
