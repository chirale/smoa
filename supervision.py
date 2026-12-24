"""Bound unattended OpenCode attempts and keep recovery decisions local."""
from __future__ import annotations

import math
import subprocess as sp
import time

import opencode_client
import thermal


class Retryable(RuntimeError):
    """Only these failures may trigger a new attempt after full cleanup."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"Agent attempt failed ({reason})")


def validate(cfg, phases):
    for key in ("agent_timeout", "idle_timeout", "test_timeout", "stop_timeout",
                "load_timeout", "thermal_timeout"):
        value = cfg.get(key, 1)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} must be a positive finite number of seconds")
    retries = cfg.get("max_retries", 2)
    if type(retries) is not int or not 0 <= retries <= 3:
        raise ValueError("max_retries must be an integer from 0 to 3")
    fallbacks = cfg.get("fallbacks", {})
    if not isinstance(fallbacks, dict) or any(
            phase not in phases or not isinstance(alias, str) or alias not in cfg["profiles"]
            for phase, alias in fallbacks.items()):
        raise ValueError("Each fallback must map an IPM phase to an existing profile")


def context_window(profile):
    """Use a local model limit only when explicitly available."""
    argv = profile["start"]
    size = profile.get("context_tokens")
    if profile["engine"] == "dwarfstar" and "--ctx" in argv:
        try:
            actual = int(argv[argv.index("--ctx") + 1])
        except (ValueError, IndexError):
            raise ValueError("Invalid DwarfStar --ctx") from None
        if size is None:
            size = actual
        elif type(size) is int:
            size = min(actual, size)
    if size is not None and (type(size) is not int or size < 512):
        raise ValueError("context_tokens must be an integer of at least 512")
    return size


def fit_prompt(required, attachments, window, reductions):
    """Budget UTF-8 bytes, preserving the request, instructions and review note."""
    # A heuristic, not a tokenizer. Allow room for OpenCode, tools and generation.
    budget = min(opencode_client.MAX_PROMPT_BYTES, window * 2 if window else 24 * 1024)
    head = "\n\n".join(required)
    space = budget - len(head.encode())
    if space < 0:
        raise Retryable("prompt_too_large")
    if not attachments:
        return head, []
    # Spread the remaining budget across excerpts, giving unused space to longer ones.
    marker = b"\n[Excerpt shortened. Inspect the repository for details.]\n"
    payloads = {label: body.encode() for label, body in attachments}
    space -= sum(len(label.encode()) + 3 for label in payloads)
    if reductions:
        # A growing tool transcript may have overflowed even on a short initial prompt.
        original = sum(map(len, payloads.values()))
        reduced = min(space, original) // (2 ** reductions)
        space = min(space, max(1024 * len(payloads), reduced))
    trimmed = []
    for remaining, label in enumerate(sorted(payloads, key=lambda k: len(payloads[k])), 1):
        raw = payloads[label]
        limit = space // (len(payloads) - remaining + 1)
        if len(raw) > limit:
            if limit < len(marker) + 128:
                raise Retryable("prompt_too_large")
            half = (limit - len(marker)) // 2
            raw = raw[:half] + marker + raw[-half:]
            trimmed.append(label)
        payloads[label] = raw
        space -= len(raw)
    parts = [label + "\n" + raw.decode("utf-8", "ignore") for label, raw in payloads.items()]
    return "\n\n".join([head, *parts]), trimmed


def watch(client, server, cfg, window, emit):
    """Observe line-delimited events. Polling, retries and stderr are not progress."""
    started = last_progress = time.monotonic()
    next_heartbeat = started + 30
    next_sample = started
    deadline = started + cfg.get("agent_timeout", 1800)
    idle = cfg.get("idle_timeout", 300)
    offset = 0
    peak_input = outputs = None
    state = None

    def metrics(now):
        elapsed = now - started
        return dict(elapsed=round(elapsed, 3), idle=round(now - last_progress, 3),
                    peak_input_tokens=peak_input, output_tokens=outputs,
                    output_tok_s=round(outputs / elapsed, 2) if outputs is not None and elapsed > 0 else None)

    try:
        while True:
            now = time.monotonic()
            if server.poll() is not None:
                raise Retryable("server_exit")
            if now >= next_sample:
                reading = thermal.read_state()
                if reading != state:
                    state = reading
                    emit("thermal", state=state)
                if state == "critical":
                    raise Retryable("thermal_critical")
                next_sample = now + 5
            if now >= deadline:
                raise Retryable("agent_timeout")
            if now - last_progress >= idle:
                raise Retryable("idle_timeout")
            if now >= next_heartbeat:
                emit("heartbeat", **metrics(now))
                next_heartbeat = now + 30
            try:
                # communicate() resumes after TimeoutExpired with cumulative stdout.
                data, _ = client.communicate(timeout=min(1, deadline-now, last_progress+idle-now))
                done = True
            except sp.TimeoutExpired as exc:
                data = exc.output or b""
                done = False
            if len(data) > 32 * 1024 * 1024:
                raise RuntimeError("OpenCode event stream exceeded 32 MiB")
            end = len(data) if done else data.rfind(b"\n", offset) + 1
            if end > offset:
                for raw in data[offset:end].split(b"\n"):
                    if not raw:
                        continue
                    event = opencode_client.event_info(raw.decode("utf-8", "replace"))
                    if event["progress"]:
                        last_progress = time.monotonic()
                    count = event["input_tokens"]
                    if count is not None:
                        peak_input = max(count, peak_input or 0)
                    if event["output_tokens"] is not None:
                        outputs = (outputs or 0) + event["output_tokens"]
                    if event["reason"]:
                        raise Retryable(event["reason"])
                    if (window and event.get("continuing") and count is not None
                            and count >= window * 0.9 and not done):
                        raise Retryable("context_limit")
                offset = end
            if done:
                return client.returncode, data.decode("utf-8", "replace")
    finally:
        emit("agent_metrics", **metrics(time.monotonic()))
