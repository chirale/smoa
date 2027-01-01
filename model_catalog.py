"""Small curated vocabulary. A name match is not a compatibility assessment."""

from importlib.resources import files
from pathlib import Path
import re
import tomllib


PATH = files("smoa_temporal").joinpath("models.toml")
_LIMIT = 1024 * 1024


def key(text):
    return re.sub("[^a-z0-9]", "", text.casefold())


def load(path=None):
    """Read the bundled catalog or a caller-selected catalog, with bounded input."""
    with (Path(path) if path is not None else PATH).open("rb") as stream:
        raw = stream.read(_LIMIT + 1)
    if len(raw) > _LIMIT:
        raise ValueError("Model catalog exceeds the size limit")
    catalog = tomllib.loads(raw.decode("utf-8-sig"))
    if type(catalog.get("schema_version")) is not int or catalog["schema_version"] != 1:
        raise ValueError("Unsupported model catalog schema")
    for kind in ("models", "quantizations"):
        rows = catalog.get(kind)
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"Model catalog requires {kind}")
        ids = set()
        profiles = set()
        gguf_codes = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Invalid model catalog entry")
            required = ("id", "name", "profile") if kind == "models" else ("id", "label", "format")
            if any(not isinstance(row.get(k), str) or not row[k].strip() for k in required):
                raise ValueError("Invalid model catalog identifier")
            if row["id"] in ids:
                raise ValueError("Duplicate model catalog identifier")
            ids.add(row["id"])
            if row.get("verification") != "unverified":
                raise ValueError("Catalog entries cannot claim measured verification")
            if kind == "models":
                aliases = row.get("aliases")
                if (not isinstance(aliases, list) or not aliases
                        or any(not isinstance(alias, str) or not key(alias) for alias in aliases)):
                    raise ValueError("Invalid model family aliases")
                if row["profile"] in profiles:
                    raise ValueError("Duplicate model catalog profile")
                profiles.add(row["profile"])
            else:
                if row["format"] not in ("gguf", "safetensors"):
                    raise ValueError("Unknown model catalog format")
                if "gguf_file_type" in row:
                    code = row["gguf_file_type"]
                    if row["format"] != "gguf" or type(code) is not int or not 0 <= code <= 2**32 - 1:
                        raise ValueError("Invalid GGUF file type in model catalog")
                    if code in gguf_codes:
                        raise ValueError("Duplicate GGUF file type in model catalog")
                    gguf_codes.add(code)
    return catalog


def families(catalog=None):
    """Legacy discovery profile aliases, now maintained in the catalog."""
    return {row["profile"]: tuple(key(alias) for alias in row["aliases"])
            for row in (catalog if catalog is not None else load())["models"]}


def gguf_label(file_type, catalog=None):
    """Resolve a known whole-file type; unknown codes stay unknown."""
    if type(file_type) is not int:
        return None
    return next((row["label"] for row in (catalog if catalog is not None else load())["quantizations"]
                 if row["format"] == "gguf" and row.get("gguf_file_type") == file_type), None)


def match(names, catalog=None):
    """Return all nominal candidates and their evidence; never pick a variant."""
    names = [(name, key(name)) for name in names if isinstance(name, str) and name]
    matches = []
    for row in (catalog if catalog is not None else load())["models"]:
        found = next(((name, alias) for alias in [row["profile"], *row["aliases"]]
                      for name, slug in names
                      if slug == key(alias) or (len(key(alias)) > 4 and key(alias) in slug)), None)
        if found:
            matches.append({"id": row["id"], "profile": row["profile"], "basis": "name_alias",
                            "name": found[0], "alias": found[1], "verification": "unverified"})
    return matches
