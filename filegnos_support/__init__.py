"""Use Filegnos' local helpers even with an older client and service."""
import hashlib
from pathlib import Path


def verified_wheel():
    """Read the pinned adapter source without installing or modifying Filegnos."""
    wheel = Path(__file__).with_name("filegnos-0.2.0-py3-none-any.whl")
    with wheel.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != (
                "df88bc223f0b200527eb5628ca5048eaf0f2c76b05955888fc29715a169edc31"):
            raise RuntimeError("The bundled Filegnos wheel failed its integrity check.")
    return wheel


try:
    from filegnos.engine_catalog import legacy_candidates
    import filegnos.engine_scan as engine_scan
except ModuleNotFoundError as exc:
    if exc.name not in {"filegnos", "filegnos.engine_catalog", "filegnos.engine_scan"}:
        raise
    # Look up only these pure-Python modules inside the pinned wheel. Keep
    # the installed Filegnos package, its socket client and sys.path intact.
    __path__ = [str(verified_wheel() / "filegnos")]
    from .engine_catalog import legacy_candidates
    from . import engine_scan
