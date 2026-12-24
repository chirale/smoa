"""Build OpenCode V2 commands and parse results without I/O."""

from __future__ import annotations

import json
import re

MAX_PROMPT_BYTES = 96 * 1024


class RecoverableError(ValueError):
    """A terminal failure for which the supervisor can try a fresh session."""

    def __init__(self, reason: str, line: int):
        super().__init__(f"OpenCode reported an error on line {line}.")
        self.reason = reason


class EmptyReportError(ValueError):
    """A completed session produced no visible deliverable."""


def command(profile: dict, phase: str, prompt: str) -> list[str]:
    """Build argv for a new session to run without a shell."""
    match = re.fullmatch(r"(?:[12][_-]?)?([IPM])(?:[_-]?[1-9][0-9]*)?", phase.upper())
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
    if size > MAX_PROMPT_BYTES:
        raise ValueError("Instructions exceed 96 KiB. Shorten the text and reference files.")
    return [
        binary, "run", "--standalone", "--agent", agent, "--model", model,
        "--title", f"SMoA-{phase}", "--format", "json", "--", prompt,
    ]


def _invalid_constant(_: str) -> None:
    raise ValueError("Invalid JSON constant.")


def _object(line: str) -> dict:
    try:
        value = json.loads(line, parse_constant=_invalid_constant)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _diagnostic(error, depth: int = 0) -> str:
    """Read error fields only, never prompts, tool output, headers or URLs."""
    if depth > 6:
        return ""
    if isinstance(error, str):
        if error.lstrip().startswith("{"):
            return _diagnostic(_object(error), depth + 1)
        return error
    if not isinstance(error, dict):
        return ""
    if error.get("type") in ("retry", "background_wait", "text", "reasoning", "tool_use"):
        return ""
    fields = ("name", "type", "code", "message", "error", "data", "properties",
              "response", "responseBody", "body", "cause")
    parts = [_diagnostic(error[key], depth + 1) for key in fields if key in error]
    for key in ("status", "statusCode", "status_code"):
        status = error.get(key)
        if isinstance(status, (str, int)) and re.fullmatch(r"[1-5][0-9]{2}", str(status)):
            parts.append(f"HTTP {status}")
    if error.get("isRetryable") is True:
        parts.append("retryable API error")
    elif error.get("isRetryable") is False:
        parts.append("nonretryable API error")
    return "\n".join(parts)


def _classify(diagnostic: str) -> str | None:
    # Normalize provider codes such as context_length_exceeded and rate-limit.
    text = re.sub(r"[_-]+", " ", diagnostic.lower())
    statuses = re.findall(
        r"\b(?:http(?:/\d(?:\.\d)?)?(?: error)?|status(?: ?code)?|(?:api|request) error)"
        r"[: =]+([45]\d\d)\b", text
    )
    if any(code in ("401", "403") for code in statuses) or re.search(
        r"authenticat|authori[sz]ation|unauthori[sz]ed|forbidden|api ?key|credentials?|permission|"
        r"provider\.(?:auth|no route|quota|unsupported|content filter)|autherror|"
        r"\btool\b|tool(?:execution|call)?error|config(?:uration)?(?:error|invalid|parse)|"
        r"\b(?:config|configuration|malformed|certificate|quota)\b|"
        r"(?:model|agent|provider) ?not ?found|(?:unknown|invalid|missing) (?:model|agent|provider)|"
        r"(?:invalid|unsupported|missing) (?:argument|parameter|option|endpoint)", text
    ):
        return None
    # Both OpenCode's old ContextOverflowError and a provider HTTP 400 can
    # describe a full context. DwarfStar reports the prompt and context sizes.
    if re.search(
        r"context ?overflow|context(?:length|window)exceeded|context (?:length|window|size|limit)(?: is)? "
        r"(?:exceeded|full|reached|too (?:long|large)|overflow)|"
        r"max(?:imum)? context (?:length|window|size)|(?:exceed\w*|too many tokens).{0,60}context|"
        r"prompt (?:is )?too long|prompt has \d+ tokens, but the configured context size|"
        r"\bcontext (?:limit|(?:is )?full)\b", text
    ):
        return "context_limit"
    if "nonretryable" in text or any(code.startswith("4") and code not in ("408", "429") for code in statuses):
        return None
    # DwarfStar's http_error() uses invalid_request_error even for 500/503.
    if statuses:
        return "request_error"
    if re.search(r"bad request|invalid request|invalidrequest|provider\.invalid|not found", text):
        return None
    if re.search(
        r"provider\.(?:transport|timeout|internal|rate limit)|retryable api error|"
        r"\b(?:request ?error|network ?error|request timed out|request timeout|"
        r"fetch failed|failed to fetch|socket hang up|connection (?:reset|refused|closed|timed out)|"
        r"econnreset|econnrefused|etimedout|eai again|ehostunreach|enetunreach|"
        r"service unavailable|internal server error|bad gateway|gateway timeout|"
        r"rate limit(?:ed)?|too many requests)\b", text
    ):
        return "request_error"
    return None


def classify_error(text: str) -> str | None:
    """Classify a failed process's stderr or a JSON error without returning it."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", text).strip()
    if text.startswith("{") and (error := _object(text)):
        return _classify(_diagnostic(error))
    return _classify("\n".join(_diagnostic(line) for line in text.split("\n")))


def _terminal_error(event: dict) -> bool:
    kind = event.get("type")
    return kind in ("error", "session.error") or (
        kind != "retry" and event.get("error") is not None
    )


def _token_count(value) -> int | None:
    # Reject booleans and numbers outside JavaScript's safe integer range.
    return value if type(value) is int and 0 <= value < 2**53 else None


def event_info(line: str) -> dict:
    """Extract progress and usage from one CLI event. parse() validates the result."""
    event = _object(line)
    kind = event.get("type")
    info = {"progress": False, "input_tokens": None, "output_tokens": None,
            "reason": None, "continuing": False}
    if not isinstance(kind, str) or kind in ("retry", "background_wait"):
        return info
    if _terminal_error(event):
        info["reason"] = _classify(_diagnostic(event))
        return info
    part = event.get("part")
    part = part if isinstance(part, dict) else {}
    if kind in ("text", "reasoning"):
        text = part.get("text")
        info["progress"] = isinstance(text, str) and bool(text.strip())
    elif kind == "tool_use":
        state = part.get("state")
        info["progress"] = isinstance(state, dict) and state.get("status") == "completed"
    elif kind in ("step_start", "step_finish"):
        info["progress"] = True
        if kind == "step_finish":
            if part.get("reason") == "length":
                info["reason"] = "output_limit"
            info["continuing"] = part.get("reason") == "tool-calls"
            tokens = part.get("tokens")
            if isinstance(tokens, dict):
                # V2 counts cached context separately and excludes reasoning
                # from visible output. Never add cumulative usage twice.
                count = _token_count(tokens.get("input"))
                cache = tokens.get("cache")
                if count is not None and isinstance(cache, dict):
                    count += sum(_token_count(cache.get(key)) or 0 for key in ("read", "write"))
                info["input_tokens"] = count
                info["output_tokens"] = _token_count(tokens.get("output"))
    return info


def parse(text: str) -> str:
    """Read NDJSON stdout only. The caller checks the exit code and artifacts."""
    chunks: list[str] = []
    session = None
    # Use LF, not splitlines, because U+2028 is valid in event text.
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        invalid = f"Invalid OpenCode event on line {number}."
        event = _object(line)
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
        if _terminal_error(event):
            reason = _classify(_diagnostic(event))
            if reason:
                raise RecoverableError(reason, number)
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
        raise EmptyReportError("OpenCode returned no text.")
    try:
        result.encode("utf-8")
    except UnicodeError:
        raise ValueError("OpenCode text cannot be encoded as UTF-8.") from None
    return result
