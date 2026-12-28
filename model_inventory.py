"""Build model records from Filegnos without importing model code or reading tensors."""

import json
import os
from pathlib import Path
import re
import stat
import struct

import filegnos_inventory
import model_catalog


_PART = re.compile(r"(.+)-(\d{1,8})-of-(\d{1,8})\.(gguf|safetensors)", re.I)
_SKIP = {".git", ".venv", "node_modules", ".locks", ".no_exist", "blobs", "refs"}
_JSON_LIMIT = 8 * 1024 * 1024
_METADATA_LIMIT = 8 * 1024 * 1024


def _metadata(source):
    return {"status": "unknown", "architecture": None, "quantization": None,
            "source": str(source), "provenance": {}}


def _gguf_metadata(path, catalog=None):
    """Read bounded GGUF v2/v3 metadata only, without entering tensor data.

    Keep the raw file_type code: mixed quantization is not an exact bit count.
    Unsupported or oversized metadata stays unknown/partial, never a guess
    based on the filename. A successful read does not validate any tensors.
    """
    result = _metadata(path)
    wanted = {"general.architecture", "general.file_type", "general.quantization_version"}
    observed = {}
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return result
        with path.open("rb") as stream:
            used = 0
            operations = 0

            def read(size):
                nonlocal used
                if size < 0 or used + size > _METADATA_LIMIT:
                    raise ValueError("GGUF metadata exceeds its read budget")
                used += size
                data = stream.read(size)
                if len(data) != size:
                    raise ValueError("Incomplete GGUF metadata")
                return data

            def number(code):
                return struct.unpack("<" + code, read(struct.calcsize("<" + code)))[0]

            def string(limit, capture=True):
                length = number("Q")
                if length > limit:
                    raise ValueError("Oversized GGUF metadata string")
                raw = read(length)
                return raw.decode("utf-8") if capture else None

            def value(kind, capture=False, in_array=False):
                nonlocal operations
                operations += 1
                if operations > 100_000:
                    raise ValueError("GGUF metadata exceeds its item budget")
                scalar = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i",
                          6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
                if kind in scalar:
                    item = number(scalar[kind])
                    return item if capture else None
                if kind == 8:
                    return string(1024 * 1024, capture)
                if kind == 9 and not in_array:
                    subtype, count = number("I"), number("Q")
                    if count > 1_000_000:
                        raise ValueError("Oversized GGUF metadata array")
                    if subtype in scalar:
                        read(count * struct.calcsize("<" + scalar[subtype]))
                    elif subtype == 8:
                        for _ in range(count):
                            value(subtype, in_array=True)
                    else:
                        raise ValueError("Unsupported GGUF metadata array type")
                    return None
                raise ValueError("Unsupported GGUF metadata value type")

            if read(4) != b"GGUF" or number("I") not in (2, 3):
                return result
            number("Q")  # tensor count; tensor headers and bytes are never read
            count = number("Q")
            if count > 4096:
                raise ValueError("Too many GGUF metadata fields")
            for _ in range(count):
                name = string(512)
                if name in observed:
                    raise ValueError("Duplicate GGUF identity metadata")
                item = value(number("I"), name in wanted)
                if name in wanted:
                    observed[name] = item
            result["status"] = "ok"
    except (OSError, ValueError, UnicodeError, struct.error):
        result["status"] = "partial" if observed else "unreadable"
    return _gguf_fields(result, observed, catalog)


def _gguf_fields(result, observed, catalog):
    """Apply the same value bounds and catalog labels to both sources."""
    architecture = observed.get("general.architecture")
    if isinstance(architecture, str) and 0 < len(architecture) <= 256:
        result["architecture"] = architecture
        result["provenance"]["architecture"] = "general.architecture"
    quantization = {}
    for field, raw in (("file_type", "general.file_type"), ("version", "general.quantization_version")):
        if type(observed.get(raw)) is int and 0 <= observed[raw] <= 2**32 - 1:
            quantization[field] = observed[raw]
            result["provenance"]["quantization." + field] = raw
    if "file_type" in quantization:
        quantization["label"] = model_catalog.gguf_label(quantization["file_type"], catalog)
        if quantization["label"] is not None:
            result["provenance"]["quantization.label"] = "models.toml:quantizations.gguf_file_type"
    result["quantization"] = quantization or None
    if result["status"] == "ok" and not (result["architecture"] or quantization):
        result["status"] = "unknown"
    return result


def _indexed_gguf(path, saved, catalog):
    result = _metadata(path)
    result.update(provider="filegnos", status="ok" if saved["parser_status"] == "complete" else "partial")
    # gguf_version describes the container. Filegnos v1 does not expose
    # general.quantization_version, so leave that optional value unset.
    return _gguf_fields(result, {"general.architecture": saved.get("architecture"),
                                 "general.file_type": saved.get("quantization_code")}, catalog)


def _config_metadata(path, config, *, indexed=False):
    result = _metadata(path)
    if config is None:
        result["status"] = "unreadable"
        return result
    # Mirror Filegnos' explicit claim. Neither a filename nor a particular
    # safetensors quantization establishes the model's framework.
    claim_fields = ("framework_claim",) if indexed else ("framework", "format")
    if any(config.get(key) == "mlx" for key in claim_fields):
        result["framework_claim"] = "mlx"
    if indexed:
        # Filegnos merges the two possible quantization blocks. Its output
        # cannot establish which block in the original file supplied a field.
        config = {"model_type": config.get("architecture"), "architectures": config.get("architectures"),
                  "quantization": config.get("quantization")}
        result["provider"] = "filegnos"
    architecture = config.get("model_type")
    source = "model_type"
    if not isinstance(architecture, str) or not architecture:
        architectures = config.get("architectures")
        architecture = architectures[0] if isinstance(architectures, list) and len(architectures) == 1 else None
        source = "architectures[0]"
    if isinstance(architecture, str) and 0 < len(architecture) <= 256:
        result["architecture"] = architecture
        result["provenance"]["architecture"] = source
    quantization = {}
    # Prefer the Transformers-style block when both schemas are present.
    for block in ("quantization_config", "quantization"):
        raw = config.get(block)
        if not isinstance(raw, dict):
            continue
        prefix = "filegnos:quantization" if indexed else block
        for field in ("bits", "group_size"):
            bound = 64 if field == "bits" else 2**20
            if type(raw.get(field)) is int and 0 < raw[field] <= bound:
                quantization[field] = raw[field]
                result["provenance"]["quantization." + field] = prefix + "." + field
        for field in ("quant_method", "mode"):
            if isinstance(raw.get(field), str) and 0 < len(raw[field]) <= 128:
                quantization["method"] = raw[field]
                result["provenance"]["quantization.method"] = prefix + "." + field
                break
        if quantization:
            break
    result["quantization"] = quantization or None
    if result["architecture"] or quantization:
        result["status"] = "ok"
    return result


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


def _sources(roots):
    """Keep explicit file selections separate from authorized directory roots."""
    seen = set()
    for root in roots:
        root = Path(root).absolute()
        try:
            if root.suffix.lower() == ".gguf" and root.is_file():
                # An explicitly selected file directly in the home directory is also allowed.
                yield root.parent, root.parent.resolve(strict=True), _individual(root)
            else:
                if root.is_symlink() or not root.is_dir():
                    continue
                boundary = root.resolve(strict=True)
                stat_root = boundary.stat()
                fingerprint = (stat_root.st_dev, stat_root.st_ino)
                if fingerprint in seen or Path.home().resolve().is_relative_to(boundary):
                    continue
                seen.add(fingerprint)
                yield root, boundary, None
        except (OSError, RuntimeError):
            continue


def _descend(folder, name):
    return (name not in _SKIP and not name.startswith(("datasets--", "spaces--"))
            and not (folder / name).is_symlink())


def _indexed_folders(root, boundary, candidates):
    """Validate indexed names without traversing directories or following a replaced link."""
    for folder in sorted(candidates):
        current = root
        try:
            for name in folder.relative_to(root).parts:
                if not _descend(current, name):
                    break
                current /= name
            else:
                if root.is_symlink() or folder.resolve(strict=True) != boundary / folder.relative_to(root):
                    continue
                # Keep indexed safetensors parts and maps in the checks even if
                # deleted, so remaining files cannot appear to be a complete set.
                names = {name for name in candidates[folder]
                         if not name.lower().endswith(".gguf") or os.path.lexists(folder / name)}
                if (any(name.endswith((".safetensors", ".safetensors.index.json")) for name in names)
                        and os.path.lexists(folder / "config.json")):
                    names.add("config.json")
                yield folder, names
        except (OSError, RuntimeError):
            continue


def scan(roots: list[Path], *, filegnos=None, adjacent=(), automatic=False, optional_roots=()) -> list[dict]:
    """Build one row per indexed GGUF variant or safetensors directory."""
    index = filegnos if filegnos is not None else filegnos_inventory.Filegnos()
    found = {}
    catalog = model_catalog.load()
    sources = list(_sources(roots))
    directories = [root for root, _, names in sources if names is None]
    nearby = [(root, boundary, None) for root, boundary, names in _sources(sorted(adjacent))
              if names is None and root not in directories]
    indexed = index.folders(directories, adjacent={root for root, _, _ in nearby},
                            automatic=automatic, optional_roots=optional_roots)
    sources.extend(nearby)
    if automatic:
        # A broad checkpoint (even / or HOME) grants no directory walk.
        # Each directory and name below must have come from an AI index match.
        known = {root for root, _, _ in sources}
        sources.extend((root, root, None) for root in indexed if root not in known)
        found.update((row["path"], row) for row in index.stored_models)
    for root, boundary, selected in sources:
        # A selected file permits an exact metadata lookup, never a search of its parent.
        folders = ([(root, selected)] if selected is not None
                   else _indexed_folders(root, boundary, indexed[root]))
        for folder, names in folders:
            repo, cache = _hf(folder)

            def allowed(file):
                if automatic and file.is_symlink():
                    # Do not let a broad checkpoint authorize arbitrary links.
                    # Snapshot links may resolve only to their own HF blobs.
                    try:
                        return cache is not None and file.resolve(strict=True).is_relative_to(cache / "blobs")
                    except (OSError, RuntimeError):
                        return False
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

            def record(path, label, fmt, info, ok, aliases, metadata, members):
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
                    "metadata": metadata,
                    "catalog_matches": model_catalog.match([name, *ids], catalog),
                })
                if automatic:
                    row = found[str(path)]
                    for member in members:
                        identity = index.identity(member)
                        if identity.get("download_status") == "incomplete":
                            row.update(complete=False, download_status="incomplete")
                        if identity.get("role") in ("projector", "adapter", "vocabulary", "metadata_only"):
                            row.update(selectable=False, role=identity["role"])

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
                if str(first) in found:
                    continue
                info = []
                metadata = _metadata(first)
                for weight, _ in group:
                    if not allowed(weight):
                        info.append((0, False))
                        continue
                    saved = index.metadata(weight, "gguf")
                    # A matching Filegnos parse already checked magic and version.
                    info.append(_size(weight, gguf=True) if saved is None else (saved["file_bytes"], True))
                    if weight == first:
                        metadata = (_indexed_gguf(first, saved, catalog) if saved is not None
                                    else _gguf_metadata(first, catalog))
                record(first, label, "gguf", info, _parts_ok([m for _, m in group if m]),
                       [first.name, first.stem], metadata, [w for w, _ in group])
            if (tensors or indices) and str(folder) not in found and (automatic or "config.json" in names):
                config = folder / "config.json"
                metadata = _metadata(config)
                ok = False
                if "config.json" in names and allowed(config):
                    saved = index.metadata(config, "json")
                    data = _json(config) if saved is None else saved
                    metadata = _config_metadata(config, data, indexed=saved is not None)
                    ok = (data is not None and all(allowed(i) for i in indices)
                          and _tensors_ok(tensors, indices))
                info = [_size(w) if allowed(w) else (0, False) for w in tensors]
                record(folder, repo or folder.name, "safetensors", info, ok, [], metadata, tensors)
                if "config.json" not in names:
                    found[str(folder)].update(selectable=False, missing_config=True)
    index.metadata_reused = sum(row["metadata"].get("provider") == "filegnos" for row in found.values())
    return [found[k] for k in sorted(found)]
