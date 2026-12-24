"""Local model weights inventory. Does not import model code or open tensors."""

import json
import os
from pathlib import Path
import re
import stat


_PART = re.compile(r"(.+)-(\d{1,8})-of-(\d{1,8})\.(gguf|safetensors)", re.I)
_SKIP = {".git", ".venv", "node_modules", ".locks", ".no_exist", "blobs", "refs"}
_JSON_LIMIT = 8 * 1024 * 1024


def _text(path, limit=_JSON_LIMIT):
    try:
        info = path.stat()
        if stat.S_ISREG(info.st_mode) and info.st_size <= limit:
            with path.open("rb") as fp:
                data = fp.read(limit + 1)
            if len(data) <= limit:
                return data.decode("utf-8-sig")
    except (OSError, UnicodeError):
        pass
    return ""


def _json(path):
    try:
        value = json.loads(_text(path))
        return value if isinstance(value, dict) else None
    except (ValueError, RecursionError):
        return None


def default_roots(home: Path, *, omlx_only=False) -> list[Path]:
    """Include candidates even if absent. Environment variables supplement standard paths."""
    home = home.absolute()

    def path(raw):
        if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
            return None
        raw = raw.strip()
        if raw.startswith("~/"):
            raw = str(home / raw[2:])
        if not os.path.isabs(raw):
            return None
        return Path(os.path.normpath(raw))

    env = os.environ.get
    hf = path(env("HF_HOME")) or (path(env("XDG_CACHE_HOME")) or home / ".cache") / "huggingface"
    studio = (path(env("UNSLOTH_STUDIO_HOME")) or path(env("STUDIO_HOME"))
              or (path(env("UNSLOTH_HOME")) or home / ".unsloth") / "studio")
    base = (path(env("OMLX_BASE_PATH"))
            or path(_text(home / "Library/Application Support/oMLX/base-path", 8192))
            or home / ".omlx")
    configured = [path(v) for v in env("OMLX_MODEL_DIR", "").split(",") if v.strip()]
    if not configured:
        settings = (_json(base / "settings.json") or {}).get("model")
        if isinstance(settings, dict):
            dirs = settings.get("model_dirs") or settings.get("model_dir")
            configured = [path(v) for v in (dirs if isinstance(dirs, list) else [dirs])]
    roots = [
        *configured, base / "models", home / ".omlx/models",
    ]
    if not omlx_only:
        roots.extend([
            path(env("HF_HUB_CACHE")), path(env("HUGGINGFACE_HUB_CACHE")),
            hf / "hub", home / ".cache/huggingface/hub",
            studio / "cache/huggingface/hub", studio / "exports",
            home / ".lmstudio/models", home / ".cache/lm-studio/models",
            home / "Models", home / "models",
        ])
    result = []
    for candidate in roots:
        if not candidate or candidate in result:
            continue
        try:
            # Prevent a generic configuration from targeting the entire home or an ancestor.
            if home.resolve().is_relative_to(candidate.resolve()):
                continue
        except (OSError, RuntimeError):
            continue
        result.append(candidate)
    return result


def _hf(folder):
    for part in (folder, *folder.parents):
        if part.parent.name == "snapshots" and part.parent.parent.name.startswith("models--"):
            repo = part.parent.parent
            return repo.name[8:].replace("--", "/"), repo
    return "", None


def _size(file, gguf=False):
    """GGUF checks cover only the file signature and minimum size, never the tensors."""
    try:
        info = file.stat()
        if not stat.S_ISREG(info.st_mode):
            return 0, False
        size = info.st_size
        if not gguf:
            return size, size > 0
        with file.open("rb", buffering=0) as fp:
            return size, size >= 24 and fp.read(4) == b"GGUF"
    except OSError:
        return 0, False


def _parts_ok(matches):
    if not matches:
        return True
    total = int(matches[0][3])
    numbers = {int(m[2]) for m in matches}
    return (len(matches) == len(numbers) == total and total > 0
            and min(numbers) == 1 and max(numbers) == total
            and all(int(m[3]) == total for m in matches))


def _tensors_ok(files, indices):
    names = {p.name for p in files}
    groups = {}
    for name in names:
        match = _PART.fullmatch(name)
        if match:
            groups.setdefault(match[1], []).append(match)
    if any(not _parts_ok(group) for group in groups.values()):
        return False
    for index in indices:
        mapping = (_json(index) or {}).get("weight_map")
        if not isinstance(mapping, dict) or not mapping:
            return False
        if not all(isinstance(v, str) and v in names for v in mapping.values()):
            return False
    return bool(files)


def _individual(file):
    """A file does not authorize a recursive scan of its containing directory."""
    match = _PART.fullmatch(file.name)
    if not match:
        return [file.name]
    with os.scandir(file.parent) as entries:
        return [entry.name for entry in entries
                if (part := _PART.fullmatch(entry.name))
                and part[1] == match[1] and part[4].lower() == "gguf"]


def scan(roots: list[Path]) -> list[dict]:
    """One row per GGUF file (or shard group) and safetensors directory. Weight bytes only."""
    found = {}
    seen = set()
    for root in roots:
        root = Path(root).absolute()
        try:
            if root.suffix.lower() == ".gguf" and root.is_file():
                # An explicitly selected file directly in the home directory is also allowed.
                folders = [(root.parent, [], _individual(root))]
                root = root.parent
                boundary = root.resolve(strict=True)
            else:
                if root.is_symlink() or not root.is_dir():
                    continue
                boundary = root.resolve(strict=True)
                stat_root = boundary.stat()
                fingerprint = (stat_root.st_dev, stat_root.st_ino)
                if fingerprint in seen or Path.home().resolve().is_relative_to(boundary):
                    continue
                seen.add(fingerprint)
                folders = os.walk(root, followlinks=False)
        except (OSError, RuntimeError):
            continue
        for directory, dirs, names in folders:
            folder = Path(directory)
            dirs[:] = sorted(d for d in dirs if d not in _SKIP
                             and not d.startswith(("datasets--", "spaces--"))
                             and not (folder / d).is_symlink())
            repo, cache = _hf(folder)

            def allowed(file):
                if not file.is_symlink():
                    return True
                try:
                    target = file.resolve(strict=True)
                    if target.is_relative_to(boundary):
                        return True
                    # A root starting inside a snapshot can also use HF blobs.
                    return cache is not None and any(
                        target.is_relative_to(parent.resolve() / "blobs")
                        for parent in (cache, cache.parent))
                except (OSError, RuntimeError):
                    return False

            def record(path, label, fmt, weights, ok, aliases):
                info = [_size(w, fmt == "gguf") if allowed(w) else (0, False) for w in weights]
                ids = [label, *aliases]
                if repo:
                    ids.extend([repo, repo.split("/")[-1]])
                elif folder != root:
                    ids.extend([folder.name, folder.relative_to(root).as_posix()])
                name = repo if repo and fmt == "safetensors" else (
                    f"{repo} · {label}" if repo else label)
                found.setdefault(str(path), {
                    "path": str(path), "name": name, "format": fmt,
                    "bytes": sum(n for n, _ in info),
                    "aliases": list(dict.fromkeys(v for v in ids if v)),
                    "complete": bool(ok and info and all(valid for _, valid in info)),
                })

            groups = {}
            tensors, indices = [], []
            for name in sorted(names):
                file = folder / name
                if name.lower().endswith(".gguf"):
                    match = _PART.fullmatch(name)
                    label = match[1] if match else file.stem
                    if re.search(r"(^|[._-])mmproj([._-]|$)", label, re.I):
                        continue
                    groups.setdefault((label, bool(match)), []).append((file, match))
                elif name.endswith(".safetensors") and name != "adapter_model.safetensors":
                    tensors.append(file)
                elif name.endswith(".safetensors.index.json"):
                    indices.append(file)
            for (label, sharded), group in groups.items():
                if sharded:
                    group.sort(key=lambda pair: int(pair[1][2]))
                first = group[0][0]
                record(first, label, "gguf", [p for p, _ in group],
                       _parts_ok([m for _, m in group if m]), [first.name, first.stem])
            if "config.json" in names and (tensors or indices):
                config = folder / "config.json"
                ok = (allowed(config) and _json(config) is not None
                      and all(allowed(i) for i in indices) and _tensors_ok(tensors, indices))
                record(folder, repo or folder.name, "safetensors", tensors, ok, [])
    return [found[k] for k in sorted(found)]
