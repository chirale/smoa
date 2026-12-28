"""Use Filegnos' local helpers even with an older client and service."""
try:
    from filegnos.engine_catalog import legacy_candidates
    import filegnos.engine_scan as engine_scan
except ModuleNotFoundError as exc:
    if exc.name not in {"filegnos", "filegnos.engine_catalog", "filegnos.engine_scan"}:
        raise
    # Look up only these pure-Python modules inside the pinned wheel. Keep
    # the installed Filegnos package, its socket client and sys.path intact.
    from filegnos_setup import verified_wheel

    __path__ = [str(verified_wheel() / "filegnos")]
    from .engine_catalog import legacy_candidates
    from . import engine_scan
