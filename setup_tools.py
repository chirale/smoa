"""Validate and publish local setup artifacts without executing their commands."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import tempfile

import diagnostics
import discovery
import setup_validation


SCAFFOLD_SCHEMA = "smoa-scaffold-v1"  # Read legacy drafts for migration only.
_LIMIT = 8 * 1024 * 1024


class _PublicationError(ValueError):
    def __init__(self, field, action):
        self.field, self.action = field, action
        super().__init__(action)


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _current(path):
    try:
        return _identity(path.lstat())
    except FileNotFoundError:
        return None


def _require_same(path, expected):
    if _current(path) != expected:
        raise _PublicationError("publication.changed", "A setup file changed during publication. Review the files and retry with new staging paths.")


def _paths(config, report, target):
    target = Path(target).expanduser().absolute()
    paths = [Path(config).expanduser().absolute(), Path(report).expanduser().absolute(),
             target, target.with_name(target.stem + ".discovery.json")]
    for path in paths:
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise _PublicationError("publication.paths", "Use direct regular-file paths, without symlink components.")
    if len({path.resolve() for path in paths}) != len(paths):
        raise _PublicationError("publication.paths", "Candidate, report and both destinations must be different files.")
    seen = set()
    for path in paths:
        info = _current(path)
        if info is not None:
            if not stat.S_ISREG(info[2]):
                raise _PublicationError("publication.paths", "Setup inputs and existing destinations must be regular files.")
            token = info[:2]
            if token in seen:
                raise _PublicationError("publication.paths", "Setup paths must not be hard-link aliases of each other.")
            seen.add(token)
    return paths


def _snapshot(path):
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_size > _LIMIT:
        raise _PublicationError("publication.destination", "Only bounded regular configuration files can be backed up or replaced.")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as file:
        if _identity(os.fstat(file.fileno())) != _identity(before):
            raise _PublicationError("publication.changed", "The configuration changed while being read. Retry after reviewing the files.")
        raw = file.read(_LIMIT + 1)
        after = os.fstat(file.fileno())
    if len(raw) > _LIMIT or _identity(after) != _identity(before):
        raise _PublicationError("publication.changed", "The configuration changed while being read. Retry after reviewing the files.")
    _require_same(path, _identity(before))
    return raw, _identity(before)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _scaffold(config, report):
    originals = {path: _snapshot(path) for path in (report, config)}
    cfg = json.loads(originals[config][0].decode("utf-8-sig"), object_pairs_hook=_unique)
    details = json.loads(originals[report][0].decode("utf-8-sig"), object_pairs_hook=_unique)
    if not (isinstance(cfg, dict) and cfg.get("_setup") == {
                "state": "awaiting_agent", "schema": SCAFFOLD_SCHEMA}
            and discovery.placeholder_fields(cfg) and isinstance(details, dict)
            and details.get("kind") == SCAFFOLD_SCHEMA and details.get("configured") is False):
        raise _PublicationError("publication.scaffold", "The existing pair is not an awaiting-agent scaffold. Choose a new output name; completed configurations are never replaced.")
    return originals


def _private_file(parent, prefix, suffix, raw):
    fd, name = tempfile.mkstemp(dir=parent, prefix=prefix, suffix=suffix)
    path = Path(name)
    owned = _identity(os.fstat(fd))[:2]
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        return path, _current(path)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        _remove_owned(path, owned)
        raise


def _remove_owned(path, token, *, unchanged=False):
    """Never unlink a path that has been replaced by somebody else's file."""
    try:
        current = _current(path)
        if current is not None and current[:2] == token[:2] and (not unchanged or current == token):
            path.unlink()
    except OSError:
        pass  # Keep a private artifact rather than risk deleting another file.


def _numbered_backup(path, raw):
    """Publish exact private bytes at the first unused Linux-style backup name."""
    temporary, identity = _private_file(path.parent, "." + path.name + ".backup-", ".tmp", raw)
    try:
        number = 0
        while True:
            suffix = ".bck" if number == 0 else f".{number}.bck"
            backup = path.with_name(path.name + suffix)
            try:
                os.link(temporary, backup)
            except FileExistsError:
                number += 1
                continue
            current = _current(backup)
            if current is None or current[:2] != identity[:2]:
                raise _PublicationError("publication.changed", "A backup changed during creation. Review the backup files before continuing.")
            return backup
    finally:
        _remove_owned(temporary, identity)


def _profile_paths(config_path):
    target = Path(config_path).expanduser().absolute()
    details = target.with_name(target.stem + ".discovery.json")
    seen = set()
    for path in (target, details):
        if any(part.is_symlink() for part in (*reversed(path.parents), path)):
            raise _PublicationError("publication.paths", "Use direct regular-file paths, without symlink components.")
        identity = _current(path)
        if identity is not None:
            if not stat.S_ISREG(identity[2]) or identity[:2] in seen:
                raise _PublicationError("publication.paths", "Configuration and report must be distinct regular files.")
            seen.add(identity[:2])
    return target, details


def require_published_profile(config_path):
    """Recheck the chosen configuration and its companion report without writing either."""
    config, report = _profile_paths(config_path)
    identities = {path: _current(path) for path in (config, report)}
    result = setup_validation.validate(config, report, defer_auth=True)
    if not result["valid"]:
        raise ValueError("Reinstallation requires a valid published configuration and discovery report.")
    for path, identity in identities.items():
        _require_same(path, identity)


def backup(config_path):
    """Back up existing config/report bytes before modifying setup."""
    backups = {}
    try:
        target, details = _profile_paths(config_path)
        identities = {path: _current(path) for path in (target, details)}
        originals = {path: _snapshot(path) for path, identity in identities.items() if identity is not None}
        for path, (raw, _) in originals.items():
            for guarded, identity in identities.items():
                _require_same(guarded, identity)
            backups["configuration" if path == target else "report"] = str(_numbered_backup(path, raw))
        for guarded, identity in identities.items():
            _require_same(guarded, identity)
        return {"valid": True, "backed_up": True, "backups": backups,
                "target": str(target), "report": str(details)}
    except (_PublicationError, OSError, ValueError, UnicodeError, RecursionError, RuntimeError) as exc:
        result = _failure(exc.field, exc.action) if isinstance(exc, _PublicationError) else _failure(
            "publication.io", "Backup did not complete. Review preserved backups and retry before changing the configuration.", issue="runtime_failure")
        return {**result, "backed_up": False, "backups": backups}


def _failure(field, action, previous=None, issue="config_invalid"):
    result = dict(previous or {})
    issues = set(result.get("issues", [])) | {issue}
    code = diagnostics.encode(issues)
    result.update(valid=False, published=False, diagnostic_code=code, issues=diagnostics.decode(code),
                  runtime_verified=False)
    result["findings"] = [*result.get("findings", []), {"issue": issue, "field": field, "action": action}]
    result.setdefault("warnings", [])
    return result


def publish(config_path, report_path, target_path, *, replace_scaffold=False, replace_existing=False,
            defer_auth=False, expected_destinations=None):
    """Freshly validate and publish, backing up every explicitly replaced file."""
    temporaries, backups, created, installed = [], {}, {}, {}
    originals = {}
    result = None
    try:
        config, report, target, details = _paths(config_path, report_path, target_path)
        source_identities = {path: _current(path) for path in (config, report)}
        cfg, data, result = setup_validation.load_and_validate(config, report, defer_auth=defer_auth)
        if not result["valid"]:
            return {**result, "published": False}
        for path, identity in source_identities.items():
            _require_same(path, identity)
        destinations = {path: _current(path) for path in (target, details)}
        if expected_destinations is not None and destinations != expected_destinations:
            raise _PublicationError("publication.changed", "The original setup changed during discovery. Review the saved files and retry.")
        existing = [identity is not None for identity in destinations.values()]
        if any(existing):
            if replace_existing:
                originals = {path: _snapshot(path) for path, identity in destinations.items() if identity is not None}
            elif replace_scaffold and all(existing):
                originals = _scaffold(target, details)
            else:
                raise _PublicationError("publication.destination", "An output file already exists. Choose a new output name, or explicitly authorize backed-up replacement with --replace-existing (--replace-scaffold only replaces a marked scaffold pair).")
        target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        payloads = {details: (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                    target: (json.dumps(cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8")}
        staged = {}
        for path, raw in payloads.items():
            temp, identity = _private_file(path.parent, "." + path.name + ".", ".tmp", raw)
            temporaries.append((temp, identity))
            staged[path] = (temp, identity)
        if originals:
            for path, (raw, _) in originals.items():
                backups[path] = _numbered_backup(path, raw)
        guards = {**source_identities, **destinations}
        for path in (details, target):
            for guarded, identity in guards.items():
                _require_same(guarded, identity)
            temp, identity = staged[path]
            _require_same(temp, identity)
            if path in originals:
                os.replace(temp, path)
            else:
                # Atomic no-replace publication of a complete private file.
                os.link(temp, path)
            published_identity = _current(path)
            if published_identity is None or published_identity[:2] != identity[:2]:
                raise _PublicationError("publication.changed", "An output changed during publication. Review the destinations and preserved backups before retrying.")
            (installed if path in originals else created)[path] = published_identity
            guards[path] = published_identity
        for path, identity in guards.items():
            _require_same(path, identity)
        return {**result, "published": True, "target": str(target), "report": str(details),
                "backups": {"configuration" if path == target else "report": str(backup)
                            for path, backup in backups.items()}}
    except (_PublicationError, OSError, ValueError, UnicodeError, RecursionError, RuntimeError) as exc:
        for path, identity in reversed(list(installed.items())):
            try:
                if _current(path) == identity:
                    temp, temporary_identity = _private_file(path.parent, "." + path.name + ".rollback-", ".tmp", originals[path][0])
                    temporaries.append((temp, temporary_identity))
                    _require_same(path, identity)
                    os.replace(temp, path)
            except (OSError, _PublicationError):
                pass  # The private backup preserves the original if rollback cannot complete.
        for path, identity in reversed(list(created.items())):
            _remove_owned(path, identity, unchanged=True)
        if isinstance(exc, _PublicationError):
            result = _failure(exc.field, exc.action, result)
        else:
            result = _failure("publication.io", "Publication did not complete. Review the destinations and any preserved backups before retrying.", result, "runtime_failure")
        if backups:
            result["backups"] = [str(path) for path in backups.values()]
        return result
    finally:
        for path, identity in reversed(temporaries):
            _remove_owned(path, identity)


def add_commands(modes):
    backup_parser = modes.add_parser("backup-setup", help="Back up existing configuration and report to numbered .bck files")
    backup_parser.add_argument("config", type=Path)
    validate = modes.add_parser("validate-setup", help="Freshly validate setup files without starting services")
    validate.add_argument("config", type=Path)
    validate.add_argument("--report", type=Path, required=True)
    validate.add_argument("--json", action="store_true", help="Print only structured findings")
    validate.add_argument("--defer-auth", action="store_true", help="Validate credential references now; check secret availability at runtime")
    publish_parser = modes.add_parser("publish-setup", help="Validate and publish a new setup configuration")
    publish_parser.add_argument("config", type=Path)
    publish_parser.add_argument("--report", type=Path, required=True)
    publish_parser.add_argument("--out", type=Path, required=True)
    publish_parser.add_argument("--defer-auth", action="store_true", help="Publish structurally valid setup with credential availability deferred to runtime")
    replacement = publish_parser.add_mutually_exclusive_group()
    replacement.add_argument("--replace-scaffold", action="store_true",
                                help="Back up and replace only a verified awaiting-agent scaffold pair")
    replacement.add_argument("--replace-existing", action="store_true",
                             help="Back up and replace existing configuration/report files")


def main(args):
    if args.mode == "backup-setup":
        result = backup(args.config)
        print(json.dumps(result, ensure_ascii=False))
    elif args.mode == "validate-setup":
        result = setup_validation.load_and_validate(args.config, args.report, defer_auth=args.defer_auth)[2]
        if getattr(args, "json", False):
            print(json.dumps(result, ensure_ascii=False))
        else:
            print("Setup is statically valid; runtime checks remain." if result["valid"] else "Setup is incomplete.")
            for finding in result["findings"]:
                print(f'{finding["field"]}: {finding["action"]}')
            print(diagnostics.format_report(result["issues"]))
    else:
        result = publish(args.config, args.report, args.out, replace_scaffold=args.replace_scaffold,
                         replace_existing=args.replace_existing, defer_auth=args.defer_auth)
        print(json.dumps(result, ensure_ascii=False))
    return 0 if result["valid"] else 1
