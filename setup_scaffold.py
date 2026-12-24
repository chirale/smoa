"""Private setup drafts handed to an assistant without discovery."""
import json
import os
from pathlib import Path
import stat

import diagnostics


SCHEMA = "smoa-scaffold-v1"


def _has_placeholder(data):
    pending = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, str) and "CHANGE_" in value:
            return True
    return False


def is_scaffold(path):
    try:
        info = Path(path).lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024 * 1024:
            return False
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return (isinstance(data, dict) and data.get("_setup") ==
                {"schema": SCHEMA, "state": "awaiting_agent"} and _has_placeholder(data))
    except (OSError, ValueError, RecursionError):
        return False


def create(target, repo):
    """Create or reuse only our marked placeholder draft; never replace files."""
    target = Path(target)
    details = target.with_name(target.stem + ".discovery.json")
    if os.path.lexists(target) or os.path.lexists(details):
        if is_scaffold(target) and details.is_file() and not details.is_symlink():
            try:
                if details.stat().st_size <= 1024 * 1024:
                    report = json.loads(details.read_text(encoding="utf-8"))
                    if report.get("kind") == SCHEMA and report.get("configured") is False:
                        return False
            except (OSError, ValueError, AttributeError, RecursionError):
                pass
        raise ValueError("Setup destination already exists. Choose a new configuration path.")
    cfg = {
        "_setup": {"schema": SCHEMA, "state": "awaiting_agent"},
        "platform": "macos-apple-silicon", "backend": "metal", "cycles": 2,
        "repository": str(repo), "checks": [], "sequence": {}, "fallbacks": {},
        "profiles": {"CHANGE_PROFILE": {
            "engine": "CHANGE_ENGINE", "backend": "metal", "port": "CHANGE_PORT",
            "model": "CHANGE_MODEL", "opencode_model": "CHANGE_PROVIDER/CHANGE_MODEL",
            "opencode_bin": "CHANGE_OPENCODE_BIN", "cwd": "CHANGE_WORKING_DIRECTORY",
            "start": ["CHANGE_ENGINE_EXECUTABLE"]}},
    }
    issues = ["checks_missing", "placeholders", "config_invalid"]
    report = {"kind": SCHEMA, "configured": False, "history_mode": "excluded",
              "history_files": 0, "matches_by_service": {},
              "diagnostic_code": diagnostics.encode(issues), "issues": issues,
              "note": "Environment bootstrap complete; awaiting assistant configuration. No discovery performed."}
    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    created = []
    descriptors = []
    try:
        for path in (details, target):
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            info = os.fstat(fd)
            created.append((path, (info.st_dev, info.st_ino)))
            descriptors.append(fd)
        for index, content in enumerate((report, cfg)):
            with os.fdopen(descriptors[index], "w", encoding="utf-8") as file:
                descriptors[index] = None
                json.dump(content, file, ensure_ascii=False, indent=2)
                file.write("\n")
    except BaseException:
        for fd in descriptors:
            if fd is not None:
                os.close(fd)
        for path, identity in reversed(created):
            try:
                info = path.lstat()
                if (info.st_dev, info.st_ino) == identity:
                    path.unlink()
            except OSError:
                pass
        raise
    return True
