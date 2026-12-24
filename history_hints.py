"""Hints from history files supplied by the caller. No shell or PATH lookup."""

from pathlib import Path
import os
import re
import shlex
import stat


_ZSH = re.compile(r"^:\s*\d+:\d+;\s*")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=")
_MODEL_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:+-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.:+-]*)*")
_SECRET = re.compile(r"(?:^|/)(?:sk-|hf_|gh[pousr]_|github_pat_|xox[baprs]-|AKIA)", re.I)
_MAX = 16384
# Explicit subcommands. A name mentioned in another command is not a launch.
_FORMS = {
    "unsloth": (("studio",), ("start", "opencode")),
    "omlx": (("serve",),),
    "ds4": ((),),
    "ds4-server": ((),),
    "opencode": (("run",), ()),
}
_FIELDS = {
    "--port": "port", "-p": "port",
    "--model-dir": "model_dir", "--model": "model", "-m": "model",
    "--ctx": "ctx", "--ctx-size": "ctx", "--context-length": "ctx",
    "--max-context-length": "ctx", "--max-seq-length": "ctx", "-c": "ctx",
}
_DWARFSTAR_FLAGS = ("--ssd-streaming", "--mtp", "--mtp-timing")
_DWARFSTAR_CACHE = "--ssd-streaming-cache-experts"
# Skip the value too. It may look like an option.
_SKIP_VALUE = {
    "--host", "-H", "--api-key", "--token", "--password", "--key", "--auth",
    "--prompt", "--title", "--agent", "--session", "--variant", "--file", "-f",
    "--log-level", "--format", "--config", "--threads", "-t",
}
# Parse wrappers as data only. Unknown options are rejected so their values
# cannot accidentally be treated as an executable. Never run uv during discovery.
_UV_FLAGS = {
    "--offline", "--no-sync", "--frozen", "--locked", "--no-config",
    "--no-python-downloads", "--no-cache", "-q", "--quiet", "-v", "--verbose",
}
_UV_VALUES = {"--directory", "--project", "--python", "-p", "--from", "--with"}


def is_dwarfstar_name(name):
    """Filename candidates only; callers must still validate the executable."""
    return (isinstance(name, str)
            and re.fullmatch(r"ds4(?:[-_.][A-Za-z0-9][A-Za-z0-9._-]*)?", name) is not None
            and Path(name).suffix.lower() not in {
                ".c", ".cc", ".cpp", ".h", ".hpp", ".o", ".a", ".so", ".dylib",
                ".gguf", ".safetensors", ".json", ".jsonc", ".toml", ".yaml", ".yml",
                ".txt", ".md", ".log", ".pyc"})


def _unfinished(text):
    """Prevent a prompt or script fragment from being read as a new command."""
    first, _, _ = text.partition("\n")
    here = re.search(r"""<<-?\s*['"]?([A-Za-z_]\w*)['"]?\s*$""", first)
    if here:
        return text.rsplit("\n", 1)[-1].strip() != here[1]
    if text.rstrip().endswith(("|", "&&")) or text.count("\x60") % 2:
        return True
    if text.count("(") > text.count(")"):
        return True
    if "'" in text or '"' in text:
        try:
            shlex.split(text, comments=True)
        except ValueError:
            return True
    return False


def _records(file: Path):
    """Read only regular files, excluding links, devices and pipes."""
    if not stat.S_ISREG(file.lstat().st_mode):
        return
    fd = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8", errors="replace") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return
        pending = ""
        for line in stream:
            line = line.rstrip("\n")
            if _ZSH.match(line) or re.fullmatch(r"#\d+", line):
                pending = ""
                line = _ZSH.sub("", line, count=1)
            if not pending and line.lstrip().startswith("#"):
                continue
            continued = line.endswith("\\")
            if len(pending) <= _MAX:
                pending += line[:-1] if continued else line
            if continued:
                continue
            if len(pending) <= _MAX and _unfinished(pending):
                pending += "\n"
                continue
            if len(pending) <= _MAX and "\ufffd" not in pending and "\n" not in pending:
                yield pending
            pending = ""


def _absolute(value, home, cwd=None):
    """Limited lexical expansion. Do not consult the environment, real homes or filesystem."""
    if not value or value.startswith("-") or _SECRET.search(value):
        return None
    root, _, tail = value.partition("/")
    if root in {"~", "$HOME", "${HOME}"}:
        value = str(home / tail.lstrip("/"))
    if value.startswith("~") or re.search(r"[\x00-\x1f$*?{}\[\]<>|;&\x60]|://", value):
        return None
    path = Path(value)
    if not path.is_absolute():
        if not cwd:
            return None
        path = Path(cwd) / path
    return os.path.normpath(path)


def _relative(value):
    """Keep a lexical relative hint, never a guessed working directory.

    The discovery resolver must check the joined path against its boundary,
    including any parent components or symlinks, before using this hint.
    """
    if (not value or value.startswith(("-", "~")) or _SECRET.search(value)
            or re.search(r"[\x00-\x1f$*?{}\[\]<>|;&\x60]|://", value)
            or Path(value).is_absolute()):
        return None
    return value


def _options(args, engine):
    words = iter(args)
    for word in words:
        if word == "--" or not word.startswith("-"):
            break  # Start of positional arguments, including prompt text.
        name, sep, value = word.partition("=")
        if name in _SKIP_VALUE:
            if not sep:
                next(words, None)
            continue
        if engine == "dwarfstar":
            if name in _DWARFSTAR_FLAGS:
                if not sep:
                    yield name, True
                continue
            if name == _DWARFSTAR_CACHE:
                # Consume even an unresolved value, so later --port survives.
                yield name, value if sep else next(words, "")
                continue
        key = _FIELDS.get(name)
        if not key:
            continue
        if engine == "opencode" and key != "model":
            continue
        if not sep:
            value = next(words, "")
        if value and not value.startswith("-"):
            yield key, value


def _cache_experts(value):
    """Accept only the literal count/GB forms supported by DwarfStar."""
    match = re.fullmatch(r"([0-9]{1,31})([gG][bB])?", value)
    if not match:
        return None
    count = int(match[1])
    budget = bool(match[2])
    limit = (2**64 - 1) // 2**30 if budget else 2**32 - 1
    if not 0 < count <= limit:
        return None
    return str(count) + ("GB" if budget else "")


def _uv_options(words, home, cwd, context):
    index = 0
    while index < len(words) and words[index].startswith("-"):
        word = words[index]
        index += 1
        if word == "--":
            break
        name, sep, value = word.partition("=")
        if name in _UV_FLAGS and not sep:
            continue
        if name not in _UV_VALUES:
            return None
        if not sep:
            if index == len(words):
                return None
            value = words[index]
            index += 1
        if not value or value.startswith("-"):
            return None
        if name in {"--directory", "--project"}:
            path = _absolute(value, home, cwd)
            if not path:
                return None
            if name == "--directory":
                cwd = path
            else:
                context["project"] = path
    return words[index:], cwd


def _uv_command(words, home, cwd):
    """Unwrap only known uv launch forms, without resolving or installing tools."""
    context = {}
    wrapper = Path(words[0]).name
    if "/" in words[0] and not _absolute(words[0], home, cwd):
        return None
    parsed = _uv_options(words[1:], home, cwd, context)
    if parsed is None:
        return None
    words, cwd = parsed
    if wrapper == "uvx":
        context["runner"] = "uv-tool"
    else:
        if words[:1] == ["tool"]:
            context["runner"] = "uv-tool"
            words = words[1:]
        else:
            context["runner"] = "uv-run"
        if words[:1] != ["run"]:
            return None
        parsed = _uv_options(words[1:], home, cwd, context)
        if parsed is None:
            return None
        words, cwd = parsed
    if not words:
        return None
    return words, cwd, context


def _hint(command, home):
    if not any(binary in command for binary in _FORMS):
        return None
    # Reject dynamic expressions and compound commands, even when quoted.
    if re.search(r"[;|<>()\x60\x00-\x08\x0b-\x1f]", command):
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars="&")
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return None
    cwd = None
    if len(words) >= 4 and words[0] == "cd" and words[2] == "&&":
        cwd = _absolute(words[1], home)
        if not cwd:
            return None
        words = words[3:]
    if any("&" in word for word in words):
        return None
    index = 0
    while index < len(words) and _ASSIGN.match(words[index]):
        if words[index].startswith("HOME="):
            return None
        index += 1
    if index == len(words):
        return None
    words = words[index:]
    if words[0] == "exec":
        # Only the plain shell builtin form; do not interpret exec options.
        words = words[1:]
        if not words or words[0].startswith("-"):
            return None
    context = {}
    if Path(words[0]).name in {"uv", "uvx"}:
        unwrapped = _uv_command(words, home, cwd)
        if unwrapped is None:
            return None
        words, cwd, context = unwrapped
    exe, *args = words
    name = Path(exe).name
    dwarfstar = is_dwarfstar_name(name)
    if name not in _FORMS and not dwarfstar:
        return None
    for prefix in _FORMS.get(name, ((),)):
        if args[:len(prefix)] == list(prefix):
            args = args[len(prefix):]
            break
    else:
        return None
    if args and not args[0].startswith("-"):
        return None
    engine = "dwarfstar" if dwarfstar else name
    hint = {"engine": engine, "exe": _absolute(exe, home, cwd) if "/" in exe else name}
    if not hint["exe"]:
        hint["exe"] = name
        relative = _relative(exe)
        if relative:
            hint["relative_exe"] = relative
    if cwd:
        hint["cwd"] = cwd
    hint.update(context)
    launch_flags = set()
    cache_experts = None
    for key, value in _options(args, engine):
        if key in _DWARFSTAR_FLAGS:
            launch_flags.add(key)
        elif key == _DWARFSTAR_CACHE:
            cache_experts = _cache_experts(value)
            if cache_experts is None:
                hint["launch_args_unresolved"] = True
            else:
                hint.pop("launch_args_unresolved", None)
        elif key in {"port", "ctx"}:
            limit = 65535 if key == "port" else 2**31 - 1
            if re.fullmatch(r"[0-9]{1,10}", value) and 0 < int(value) <= limit:
                hint[key] = int(value)
        elif key == "model_dir" and engine == "omlx":
            hint.pop("model_dir", None)
            hint.pop("relative_model_dir", None)
            path = _absolute(value, home, cwd)
            if path:
                hint[key] = path
            elif relative := _relative(value):
                hint["relative_model_dir"] = relative
        elif key == "model" and not _SECRET.search(value):
            hint.pop("model_id", None)
            hint.pop("model_path", None)
            hint.pop("relative_model_path", None)
            if (engine == "dwarfstar" or value.startswith(("/", "~", "$", "./", "../"))
                    or (engine != "opencode" and value.lower().endswith((".gguf", ".safetensors")))):
                path = _absolute(value, home, cwd)
                if path and engine != "opencode":
                    hint["model_path"] = path
                elif engine != "opencode" and (relative := _relative(value)):
                    hint["relative_model_path"] = relative
            elif _MODEL_ID.fullmatch(value):
                hint["model_id"] = value
    launch_args = [flag for flag in _DWARFSTAR_FLAGS if flag in launch_flags]
    if cache_experts is not None:
        launch_args.extend([_DWARFSTAR_CACHE, cache_experts])
    if launch_args:
        hint["launch_args"] = launch_args
    # A name prefix alone does not establish that a helper is an inference
    # server. Variants need recognized launch options as additional evidence.
    if dwarfstar and name not in {"ds4", "ds4-server"} and not any(
            field in hint for field in ("port", "model_path", "relative_model_path")):
        return None
    return hint


def collect(files: list[Path], home: Path) -> list[dict]:
    """Preserve input file order and line order within each file."""
    if not home.is_absolute():
        raise ValueError("An absolute home directory is required")
    hints = []
    for file in files:
        try:
            for record in _records(file):
                hint = _hint(record, home)
                if hint:
                    hints.append(hint)
        except OSError:
            continue
    return hints
