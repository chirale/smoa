"""User-invoked SMoA removal. Inspect known paths even if the command is missing."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys

# The launcher runs isolated Python. Load the helper from this checkout only.
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import install_state as state


CACHE_NAME = re.compile(r"launcher-source(?:-v[0-9]+)?")
CACHE_SCHEMA = "smoa-cache-backup-v1"


def cache_root():
    return Path.home().absolute() / ".cache/smoa"


def cache_path(name):
    if not isinstance(name, str) or not CACHE_NAME.fullmatch(name):
        raise ValueError("Expected a launcher cache name, for example launcher-source-v12.")
    return cache_root() / name


def _display(value):
    text = str(value)
    return text if text.isprintable() else ascii(text)


def _entries(root, pattern):
    """Report candidates by name only. Check ownership and contents on selection."""
    try:
        state.check_parents(root)
        state._check(root, directory=True)
        for path in sorted(root.iterdir()):
            if pattern.fullmatch(path.name):
                yield path
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        print("  Skipped:", _display(exc))


def inventory():
    dest, launcher = state.locations()
    print("SMoA paths for this account (no changes yet)")
    for label, path in (("Command", launcher), ("Configuration, kept", Path.home() / ".config/smoa"),
                        ("Backups, kept", dest.parent / "backups")):
        try:
            state.check_parents(path)
            if os.path.lexists(path):
                print(f"  {label}: {_display(path)}")
            elif path == launcher:
                print(f"  Command absent: {_display(path)}")
        except (OSError, ValueError) as exc:
            print("  Skipped:", _display(exc))
    for path in _entries(dest.parent, state.VERSION_NAME):
        print(f"  Program candidate: {_display(path)}  (--version {path.name})")
    for path in _entries(cache_root(), CACHE_NAME):
        print(f"  Launcher cache candidate: {_display(path)}  (--cache {path.name})")
    print("Filegnos, profiles, credentials, calibrations and models stay in place.")


def _git(root, *args):
    # Read Git metadata only. Never run checkout hooks, worktree filters or fetch.
    env = {"PATH": os.defpath + os.pathsep + os.environ.get("PATH", ""),
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0"}
    result = subprocess.run(["git", "--no-optional-locks", "--no-replace-objects",
                             "--git-dir", str(root / ".git"), "--work-tree", str(root),
                             "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *args],
                            cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    if result.returncode:
        raise ValueError(f"Cannot verify the launcher checkout at {root}.")
    return result.stdout


def _checkout_files(root, folders):
    """Visit known directories only, propagating permission errors."""
    pending = [root]
    while pending:
        folder = pending.pop()
        state._check(folder, directory=True)
        for path in folder.iterdir():
            if path == root / ".git":
                continue
            name = path.relative_to(root).as_posix()
            if name in folders:
                pending.append(path)
            else:
                yield name, path


def cache_snapshot(root):
    """Require a clean SMoA clone, including ignored files and the staged index."""
    state.check_parents(root)
    state._protect_active(root)
    state._check(root, directory=True)
    git_dir = root / ".git"
    state._check(git_dir, directory=True)
    for name in ("config", "HEAD", "index"):
        state._check(git_dir / name)
    for name in ("refs", "objects"):
        state._check(git_dir / name, directory=True)
    if os.path.lexists(git_dir / "commondir"):
        raise ValueError(f"Expected an independent launcher checkout at {root}.")
    origin = _git(root, "config", "--local", "--no-includes", "--get", "remote.origin.url").strip()
    if origin not in (b"https://github.com/chirale/smoa.git", b"https://github.com/chirale/smoa"):
        raise ValueError(f"Unrecognized launcher cache origin at {root}.")
    heads = _git(root, "rev-parse", "HEAD", "refs/remotes/origin/HEAD").splitlines()
    if len(heads) != 2 or heads[0] != heads[1]:
        raise ValueError("The launcher checkout has a different local revision.")
    tracked = {}
    for entry in _git(root, "ls-tree", "-r", "-z", "HEAD").split(b"\0"):
        if not entry:
            continue
        attributes, name = entry.split(b"\t", 1)
        mode, kind, oid = attributes.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError("The launcher checkout contains a link or submodule.")
        tracked[os.fsdecode(name)] = (mode, oid)
    if not state._CORE <= tracked.keys():
        raise ValueError("Incomplete SMoA launcher checkout.")
    index = _git(root, "ls-files", "--stage", "-z")
    if index != b"".join(mode + b" " + oid + b" 0\t" + os.fsencode(name) + b"\0"
                          for name, (mode, oid) in tracked.items()):
        raise ValueError("The launcher checkout has staged changes.")
    # Compare committed blobs directly. Git status can run user-defined filters
    # and ignores untracked files that must not be moved with the cache.
    folders = {parent.as_posix() for name in tracked for parent in Path(name).parents}
    seen = set()
    for name, path in _checkout_files(root, folders):
        if name not in tracked:
            raise ValueError(f"Unexpected file in launcher cache: {path}")
        info = state._check(path)
        mode, oid = tracked[name]
        digest = hashlib.new("sha256" if len(oid) == 64 else "sha1")
        digest.update(f"blob {info.st_size}\0".encode())
        with state._open(path) as stream:
            for chunk in iter(lambda: stream.read(1024 * 128), b""):
                digest.update(chunk)
        if digest.hexdigest().encode() != oid or bool(info.st_mode & stat.S_IXUSR) != (mode == b"100755"):
            raise ValueError(f"Local changes in launcher cache: {path}")
        seen.add(name)
    if seen != tracked.keys():
        raise ValueError(f"Missing files in launcher cache: {root}")
    return heads[0].decode("ascii")


def _restore_plan(backup):
    record = state.backup_record(backup)
    if record.get("schema") != CACHE_SCHEMA:
        return state.restore_plan(backup)
    target = cache_path(record.get("name"))
    state.check_parents(target)
    if os.path.lexists(target):
        raise ValueError(f"Restore destination is occupied: {target}")
    saved = backup / "cache"
    if cache_snapshot(saved) != record.get("revision"):
        raise ValueError("The saved launcher checkout changed.")
    return record, [(saved, target)]


def _confirm():
    if sys.stdin is None or not sys.stdin.isatty():
        raise ValueError("Confirmation needs an interactive terminal. Use --dry-run for a preview.")
    print("Proceed? [y/N] > ", end="", flush=True)
    try:
        return input().strip().casefold() in {"y", "yes", "s", "si", "sì"}
    except (EOFError, KeyboardInterrupt):
        return False


def main():
    parser = argparse.ArgumentParser(prog="uninstall.sh", allow_abbrev=False,
                                     description="Inspect SMoA and reversibly archive one group at a time.")
    parser.add_argument("--dry-run", action="store_true", help="Preview without changing files")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--version", metavar="X.Y", help="Select a program and its command if linked to it")
    action.add_argument("--cache", metavar="NAME", help="Select one inactive, unmodified launcher checkout")
    action.add_argument("--restore", nargs="?", const="", metavar="BACKUP", help="Restore the latest or a selected backup")
    args = parser.parse_args()
    os.umask(0o077)
    inventory()
    if args.restore is not None:
        backup = state.backup_path(args.restore or None)
        record, moves = _restore_plan(backup)
        print(f"Restore SMoA from {_display(backup)}")
        for source, target in moves:
            print(f"  {_display(source)} -> {_display(target)}")
    elif args.cache is not None:
        cache = cache_path(args.cache)
        state.check_parents(cache)
        if not os.path.lexists(cache):
            print("Selected launcher cache is absent. Nothing to archive.")
            return
        revision = cache_snapshot(cache)
        print(f"Archive this launcher cache under {_display(state._check_backup_root())}:\n  {_display(cache)}")
    else:
        selected = state.inspect(version=args.version)
        if selected.status == "absent":
            print(f"No command or program for SMoA {selected.version} to archive. Other components stay in place.")
            return
        if not selected.can_archive:
            raise ValueError(selected.reason)
        dest = state.program_path(selected.version)
        state._protect_active(dest)
        if selected.reason:
            print(_display(selected.reason))
        print(f"Archive only these paths under {_display(state._check_backup_root())}:")
        if selected.files:
            print(" ", _display(dest))
        if selected.wrapper:
            print(" ", _display(state.locations()[1]))
            print("The command will be unavailable until reinstalled or restored.")
    if args.dry_run:
        return
    if not _confirm():
        print("Cancelled.")
        return
    with state.locked():
        if args.restore is not None:
            if record.get("schema") == CACHE_SCHEMA:
                if _restore_plan(backup) != (record, moves):
                    raise ValueError("Cache backup changed after preview.")
                cache_root().mkdir(mode=0o700, parents=True, exist_ok=True)
                state.move_pair(moves)
            else:
                state.restore(backup, (record, moves))
            print("Selected SMoA components restored.")
            return
        if args.cache is not None:
            if cache_snapshot(cache) != revision:
                raise ValueError("Launcher cache changed after preview.")
            backup = state.archive_group({"schema": CACHE_SCHEMA, "name": args.cache, "revision": revision},
                                         [(cache, "cache")])
        else:
            backup = state.archive(selected)
        print("SMoA backup saved at", _display(backup))
        print("To undo:", _display(shlex.join(["sh", str(state.SOURCE / "uninstall.sh"), "--restore", str(backup)])))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("SMoA interrupted. Check the reported paths before retrying.") from None
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as exc:
        raise SystemExit("SMoA stopped. " + _display(exc)) from None
