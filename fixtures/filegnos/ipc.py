"""Metadata-only Filegnos v1 fixture, limited to requested temporary trees."""
from pathlib import Path
import tempfile


_requested = set()


def request(message):
    method, params = message["method"], message.get("params", {})
    base = Path(tempfile.gettempdir()).resolve()
    if method == "capabilities":
        _requested.clear()
        result = {"api_version": 1}
    elif method == "status":
        result = {"roots": [{"path": str(base), "complete": True, "generation": 1,
                             "scanned_ns": 1, "exclusions": {"paths": [], "mount_paths": []}}]}
    elif method == "get":
        path = Path(params["path"])
        if base not in path.resolve().parents:
            raise AssertionError(f"Unexpected path outside test storage: {path}")
        if path.is_dir():
            _requested.add(path)
            info = path.lstat()
            result = dict(path=str(path), kind="directory", root=str(base), coverage_complete=True,
                          dev=str(info.st_dev), ino=str(info.st_ino), mtime_ns=info.st_mtime_ns,
                          ctime_ns=info.st_ctime_ns)
        else:
            result = None
    elif method == "search":
        paths = sorted({path for root in _requested for path in root.rglob("*")
                        if params["query"] in str(path).lower() and not path.is_dir()})
        start = params["offset"]
        result = [dict(path=str(path), root=str(base), kind="symlink" if path.is_symlink() else "file",
                       semantic_status="pending") for path in paths[start:start + params["limit"]]]
        if "category" in params:
            result = []
    else:
        raise AssertionError(f"Unexpected Filegnos request: {method}")
    return {"jsonrpc": "2.0", "id": message["id"], "result": result}
