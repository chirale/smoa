"""Local service checks. Management APIs only, without generation."""

import http.client
from pathlib import Path
import time


def _read(p, api, left, route):
    """Retry reads only while the service returns 503 or is not ready."""
    while True:
        timeout = min(3, left())
        try:
            data = api(p, route, timeout)
        except (ConnectionError, TimeoutError, http.client.RemoteDisconnected):
            time.sleep(min(.2, left()))
            continue
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError(f"Invalid status from {route}")
        return data


def _studio_active(p, api, left, path):
    status = _read(p, api, left, "/api/inference/status")
    if "active_model" not in status and "model_identifier" not in status:
        raise RuntimeError("Studio does not report which model is active")
    for field in ("model_identifier", "active_model"):
        if status.get(field) is not None and not isinstance(status[field], str):
            raise RuntimeError("Studio returned an invalid identifier")
    identifier = status.get("model_identifier") or status.get("active_model")
    if identifier is None or identifier == "":
        return False
    # active_model may be only a filename, insufficient to distinguish weights with the same name.
    reported = Path(identifier)
    if not reported.is_absolute() or reported.resolve() != path:
        raise RuntimeError("Studio reports a different model or an unverifiable path")
    return True


def prepare(p, api, left):
    """Start loading from disk in Studio before querying the catalog."""
    if p.get("engine") != "unsloth" or not p.get("studio_model_path"):
        return
    if not p.get("key_env") and not p.get("opencode_auth") and not p.get("auth_default"):
        raise ValueError("Explicit Studio loading requires key_env or OpenCode credentials")
    path = Path(p["studio_model_path"])
    if not path.is_absolute() or not (path.is_file() or path.is_dir()):
        raise ValueError("studio_model_path must be an existing absolute path")
    path = path.resolve(strict=True)
    _read(p, api, left, "/api/health")
    if _studio_active(p, api, left, path):
        return
    # Do not retry the POST after a timeout. The backend may already have accepted it.
    result = api(p, "/api/inference/load", left(), {"model_path": str(path)})
    if (not isinstance(result, dict) or result.get("error")
            or not isinstance(result.get("model"), str) or not result["model"].strip()
            or not isinstance(result.get("status"), str) or not result["status"].strip()
            or result["status"].casefold() in {"error", "failed", "cancelled", "canceled"}):
        raise RuntimeError("Studio did not confirm loading")
    if not _studio_active(p, api, left, path):
        raise RuntimeError("Studio does not report the active model after loading")


def verify_residency(p, api, left, after):
    """Return True if the requested profile is the only resident model and is ready."""
    if p.get("engine") != "omlx" or not p.get("omlx_check_residency"):
        return False
    while True:
        records = _read(p, api, left, "/v1/models/status").get("models")
        if not isinstance(records, list):
            raise RuntimeError("oMLX does not provide model status")
        target = None
        for row in records:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not row["id"] or type(row.get("loaded")) is not bool
                    or type(row.get("is_loading")) is not bool):
                raise RuntimeError("oMLX does not unambiguously report the status of each model")
            if row["id"] == p["model"]:
                if target is not None:
                    raise RuntimeError("Duplicate oMLX profile ID")
                target = row
            elif row["loaded"] or row["is_loading"]:
                raise RuntimeError("oMLX reports another model in memory or loading")
        if target is None:
            raise RuntimeError("Profile missing from oMLX status")
        if target["is_loading"]:
            time.sleep(min(.2, left()))
            continue
        if after and not target["loaded"]:
            raise RuntimeError("oMLX did not load the requested model")
        return target["loaded"]
