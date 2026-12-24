"""Build OpenCode V2 commands and parse results without I/O."""

import json
import re


def command(profile: dict, phase: str, prompt: str) -> list[str]:
    """Build argv for a new session to run without a shell."""
    match = re.fullmatch(r"(?:[12][_-]?)?([IPM])(?:[_-]?[12])?", phase.upper())
    if not match:
        raise ValueError("Unrecognized IPM phase.")
    agent = "build" if match.group(1) == "M" else "plan"
    model = profile.get("opencode_model")
    if not isinstance(model, str) or not re.fullmatch(r"[^\s/\x00-][^\s/\x00]*/[^\s/\x00][^\s\x00]*", model):
        raise ValueError("Specify the OpenCode model as provider/model.")
    binary = profile.get("opencode_bin", "opencode")
    if not isinstance(binary, str) or not binary.strip() or "\x00" in binary:
        raise ValueError("Invalid OpenCode path.")
    if not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt:
        raise ValueError("Missing or invalid instructions.")
    # Leave room below the common 128 KiB limit per argument.
    try:
        size = len(prompt.encode("utf-8"))
    except UnicodeError:
        raise ValueError("Instructions cannot be encoded as UTF-8.") from None
    if size > 96 * 1024:
        raise ValueError("Instructions exceed 96 KiB. Shorten the text and reference files.")
    return [
        binary, "run", "--standalone", "--agent", agent, "--model", model,
        "--title", f"SMoA-{phase}", "--format", "json", "--", prompt,
    ]


def _invalid_constant(_: str) -> None:
    raise ValueError("Invalid JSON constant.")


def parse(text: str) -> str:
    """Read NDJSON stdout only. The caller checks the exit code and artifacts."""
    chunks: list[str] = []
    session = None
    # Use LF, not splitlines, because U+2028 is valid in event text.
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        invalid = f"Invalid OpenCode event on line {number}."
        try:
            event = json.loads(line, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise ValueError(invalid) from None
        if not isinstance(event, dict):
            raise ValueError(invalid)
        kind = event.get("type")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError(invalid)
        if "sessionID" in event:
            sid = event["sessionID"]
            if not isinstance(sid, str) or not sid.strip():
                raise ValueError(invalid)
            if session is not None and session != sid:
                raise ValueError("Multiple sessions in one OpenCode result.")
            session = sid
        if kind in {"error", "session.error"} or (
            kind != "retry" and event.get("error") is not None
        ):
            raise ValueError(f"OpenCode reported an error on line {number}.")
        if kind == "text":
            part = event.get("part")
            if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                raise ValueError(invalid)
            chunks.append(part["text"])
        elif kind == "tool_use":
            part = event.get("part")
            state = part.get("state") if isinstance(part, dict) else None
            if not isinstance(state, dict) or state.get("status") not in {"completed", "error"}:
                raise ValueError(invalid)
            if state["status"] == "error":
                raise ValueError(f"OpenCode tool failed on line {number}.")
        # retry and background_wait are notifications, not a terminal result.
    result = "".join(chunks).strip()
    if not result:
        raise ValueError("OpenCode returned no text.")
    try:
        result.encode("utf-8")
    except UnicodeError:
        raise ValueError("OpenCode text cannot be encoded as UTF-8.") from None
    return result
