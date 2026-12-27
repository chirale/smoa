"""Read-only Filegnos v1 queries for scoped validation and index-wide AI inventory."""
from contextlib import contextmanager
import os
from pathlib import Path
import stat


class FilegnosError(Exception):
    """The client or the required read-only service is unavailable."""


class IndexCoverageError(Exception):
    """Filegnos responded, but discovery needs a fresh checkpoint."""


class _FrameTooLarge(FilegnosError):
    pass


class Filegnos:
    """Keep automatic inventory separate from strict, explicitly scoped lookups."""

    def __init__(self, request=None):
        if request is None:
            try:
                from filegnos.ipc import request
            except ImportError:
                raise FilegnosError("This Python interpreter cannot import the Filegnos client.") from None
        self._request = request
        self._indexed = {}
        self._weights = {}
        self._snapshot = None
        self._gaps = {}
        self._root_count = None
        self.stored_models = []
        self.metadata_reused = 0

    def _call(self, method, **params):
        try:
            reply = self._request({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        except (OSError, ValueError, RecursionError):
            raise FilegnosError("Cannot query Filegnos. Check the local 'filegnos serve' process "
                                "and socket permissions.") from None
        if not isinstance(reply, dict) or reply.get("jsonrpc") != "2.0" or reply.get("id") != 1:
            raise FilegnosError("Invalid Filegnos response.")
        if "error" in reply:
            error = reply["error"]
            if isinstance(error, dict) and error.get("code") == -32001:
                raise _FrameTooLarge("Filegnos response exceeds the frame limit.")
            raise FilegnosError(f"Filegnos {method} failed. Check the index.")
        if "result" not in reply:
            raise FilegnosError("Missing Filegnos result.")
        return reply["result"]

    def check(self):
        """Check the server even when there are no model directories yet."""
        capabilities = self._call("capabilities")
        if not isinstance(capabilities, dict) or capabilities.get("api_version") != 1:
            raise FilegnosError("SMoA requires Filegnos API v1.")

    def search(self, query="", *, category=None):
        # A page of enriched nodes can exceed 64 KiB even below the item limit.
        offset, limit = 0, 32
        while True:
            try:
                filters = {} if category is None else {"category": category}
                page = self._call("search", query=query, limit=limit, offset=offset, **filters)
            except _FrameTooLarge:
                if limit == 1:
                    raise
                limit //= 2
                continue
            if not isinstance(page, list) or len(page) > limit:
                raise FilegnosError("Invalid Filegnos search page.")
            for node in page:
                if not isinstance(node, dict) or not isinstance(node.get("path"), str) or not node.get("kind"):
                    raise FilegnosError("Invalid Filegnos node.")
                path = Path(node["path"])
                if not path.is_absolute() or ".." in path.parts or "\0" in str(path):
                    raise FilegnosError("Invalid Filegnos path.")
                if self._snapshot is not None:
                    root = node.get("root")
                    owner = self._snapshot.get(root) if isinstance(root, str) else None
                    if not owner or not path.is_relative_to(root):
                        raise FilegnosError("Filegnos returned a path outside its checkpoint.")
                    exclusions = owner["exclusions"]
                    if any(path.is_relative_to(p) for p in (*exclusions["paths"], *exclusions["mount_paths"])):
                        continue
                yield path, node
            if len(page) < limit:
                return
            offset += len(page)

    def _checkpoints(self):
        try:
            roots = self._call("status")["roots"]
            if not isinstance(roots, list):
                raise TypeError
            result = {}
            for row in roots:
                root = row["path"]
                exclusions = row["exclusions"]
                if (not Path(root).is_absolute() or ".." in Path(root).parts or root in result
                        or not isinstance(row["complete"], bool)
                        or not isinstance(row["generation"], int)
                        or not isinstance(row["scanned_ns"], int)
                        or any(not isinstance(exclusions[key], list)
                               or not all(isinstance(p, str) and Path(p).is_absolute() for p in exclusions[key])
                               for key in ("paths", "mount_paths"))):
                    raise TypeError
                result[root] = row
            return result
        except (TypeError, KeyError, ValueError):
            raise FilegnosError("Invalid Filegnos checkpoint data. Check the server version.") from None

    @contextmanager
    def snapshot(self):
        """Check generations around both engine and model queries, including pagination."""
        self.check()
        before = self._checkpoints()
        self._snapshot = before
        self._root_count = len(before)
        self._gaps.clear()
        try:
            yield
            self._verify_snapshot(before)
        finally:
            self._snapshot = None

    def _verify_snapshot(self, before):
        after = self._checkpoints()
        if before.keys() != after.keys() or any(
                before[key]["generation"] != after[key]["generation"] for key in before):
            raise IndexCoverageError("The Filegnos index changed during discovery. Retry the inventory.")

    @staticmethod
    def current_file(path, node):
        """Compare native paths and file identities, including Windows case normalization."""
        try:
            if node["kind"] != "file" or Path(node["path"]) != path:
                return False
            info = path.lstat()
            return (stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400
                    and (str(info.st_dev), str(info.st_ino), info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    == (node["dev"], node["ino"], node["size"], node["mtime_ns"], node["ctime_ns"]))
        except (OSError, KeyError, TypeError, ValueError):
            return False

    def _check_root(self, root, checkpoints):
        node = self._call("get", path=str(root))
        if node is None:
            return "not_indexed"
        if Path(node["path"]) != root or node["kind"] != "directory":
            return "stale"
        owner = checkpoints.get(node["root"])
        if not owner or owner["complete"] is not True or node["coverage_complete"] is not True:
            return "incomplete"
        exclusions = owner["exclusions"]
        for raw in [*exclusions["paths"], *exclusions["mount_paths"]]:
            if root.is_relative_to(raw) or Path(raw).is_relative_to(root):
                return "excluded"
        # An unchanged root cannot rule out new weights deep in another branch.
        try:
            info = root.lstat()
        except OSError:
            return "stale"
        if (str(info.st_dev), str(info.st_ino), info.st_mtime_ns, info.st_ctime_ns) != (
                node["dev"], node["ino"], node["mtime_ns"], node["ctime_ns"]):
            return "stale"
        self._indexed[root] = owner["scanned_ns"]
        return None

    def folders(self, roots, *, adjacent=(), automatic=False, optional_roots=()):
        """Group indexed model filenames by authorized root and parent directory."""
        self._indexed.clear()
        self._weights.clear()
        self.metadata_reused = 0
        self.stored_models.clear()
        if self._snapshot is None:
            self.check()
        if not roots and not adjacent and not automatic:
            return {}
        try:
            before = self._snapshot if self._snapshot is not None else self._checkpoints()
            if automatic:
                self._gaps.update({path: "incomplete" for path, row in before.items() if not row["complete"]})
            problems = []
            for root in roots:
                reason = self._check_root(root, before)
                if reason and (automatic or root in optional_roots):
                    self._gaps[str(root)] = reason
                elif reason:
                    problems.append(f"{str(root)!r} ({reason})")
            if problems:
                raise IndexCoverageError("Filegnos cannot cover these model directories: "
                                         + ", ".join(problems) + ". Refresh their Filegnos index "
                                         "and enrichment, then retry.")
            candidates = {root: {} for root in (*roots, *adjacent)}
            if automatic:
                if self._snapshot is None:
                    raise ValueError("Automatic inventory requires a Filegnos snapshot.")
                self._all_models(candidates)
                return candidates
            # Scoped validation never opens or reports unrelated paths.
            suffixes = (".gguf", ".safetensors") if roots else (".gguf",)
            for suffix in suffixes:
                for path, node in self.search(suffix):
                    if node["kind"] == "directory" or not path.name.lower().endswith(
                            (".gguf", ".safetensors", ".safetensors.index.json")):
                        continue
                    gguf = path.suffix.lower() == ".gguf"
                    if gguf and path.parent in adjacent:
                        # DwarfStar can keep weights directly beside its server.
                        # This authorizes neither a recursive search nor other formats.
                        candidates[path.parent].setdefault(path.parent, set()).add(path.name)
                        self._weights[path] = node
                    for root in self._indexed:
                        if path.parent.is_relative_to(root):
                            candidates[root].setdefault(path.parent, set()).add(path.name)
                            if gguf:
                                self._weights[path] = node
            # Other roots can shift pagination too. Never use a mixed snapshot.
            if self._snapshot is None:
                self._verify_snapshot(before)
            return candidates
        except (TypeError, KeyError, AttributeError):
            raise FilegnosError("Invalid Filegnos inventory. Check the server version.") from None

    def _all_models(self, candidates):
        # A category search finds extensionless store objects. Name queries also
        # include snapshot links, pending files, split weights and shard maps.
        seen = set()
        preferred = sorted(self._indexed, key=lambda p: len(p.parts), reverse=True)
        for filters in ({"category": "model"}, {"category": "model_candidate"},
                        {"query": ".gguf"}, {"query": ".safetensors"}):
            for path, node in self.search(**filters):
                if path in seen or node["kind"] not in ("file", "symlink"):
                    continue
                seen.add(path)
                root = Path(node["root"])
                if path == root:
                    continue
                if path.name.lower().endswith((".gguf", ".safetensors", ".safetensors.index.json")):
                    # Preserve the checkpoint boundary even when it is a home
                    # or volume root. Only indexed model names will be visited.
                    root = next((p for p in preferred if path.is_relative_to(p)), root)
                    candidates.setdefault(root, {}).setdefault(path.parent, set()).add(path.name)
                    self._weights[path] = node
                else:
                    identity = node.get("model_identity") or {}
                    if (identity.get("role") != "weights" or not identity.get("tags")
                            or identity.get("source") != "installed" or not self.current_file(path, node)):
                        continue
                    # A manifest-linked blob has no standalone launch path.
                    # Display the tag and identity without creating a runnable profile.
                    tags = identity["tags"]
                    if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
                        continue
                    self.stored_models.append({
                        "path": str(path), "name": tags[0], "aliases": tags, "store": "ollama",
                        "format": node["format"], "bytes": node["size"], "selectable": False,
                        "complete": False if identity.get("download_status") == "incomplete" else None,
                        "download_status": identity.get("download_status", "unknown"),
                        "metadata": {"provider": "filegnos", "architecture": identity.get("architecture"),
                                     "quantization": {"label": identity.get("quantization")}}})
                self._indexed[root] = self._snapshot[node["root"]]["scanned_ns"]

    def identity(self, path):
        node = self._weights.get(path)
        if node and self.current_file(path, node):
            return node.get("model_identity") or {}
        return {}

    def metadata(self, path, parser):
        """Only reuse parsed evidence for an authorized file that still matches.

        Snapshot links carry no parsed fields. Look up the current regular
        target, including extensionless GGUF blobs, after SMoA checks scope.
        """
        try:
            target = path.resolve(strict=True) if path.is_symlink() else path
            node = self._weights.get(target)
            if node is None:
                node = self._call("get", path=str(target))
            if not isinstance(node, dict) or not self.current_file(target, node):
                return None
            state = node.get("semantic_status")
            if state not in ("ready", "skipped"):
                return None
            if not os.access(target, os.R_OK):
                return None
            size = node["size"]
            details = node["details"]
            data = details["metadata"]
            if data.get("parser") != parser:
                return None
            if parser == "json":
                if target.name.lower() == "config.json" and state == "ready" and details["bytes_read"] == size:
                    return data
                return None
            if (node.get("format") != "gguf" or size < 24 or data.get("gguf_version") not in (2, 3)
                    or "magic:GGUF" not in details["evidence"]):
                return None
            if state == "ready" and data.get("parser_status") == "complete":
                return dict(data, file_bytes=size)
            # Filegnos preserves fields parsed before a large tokenizer array.
            if (state == "skipped" and data.get("parser_status") == "partial"
                    and any(item.startswith("limit:") for item in details["evidence"])
                    and (data.get("architecture") or "quantization_code" in data)):
                return dict(data, file_bytes=size)
        except (OSError, RuntimeError, KeyError, AttributeError, TypeError, _FrameTooLarge):
            # Missing or oversized optional details require a bounded local read.
            return None

    def report(self):
        return {"indexed_roots": list(map(str, self._indexed)),
                "checkpoint_count": self._root_count,
                "coverage_gaps": [{"path": p, "reason": reason} for p, reason in self._gaps.items()],
                "metadata_reused": self.metadata_reused,
                "metadata_note": "Filegnos v1 omits the optional GGUF quantization version.",
                "oldest_checkpoint_ns": min(self._indexed.values(), default=None),
                "freshness": "New model directories may be missing until Filegnos rescans."}
