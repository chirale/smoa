"""Observe macOS thermal pressure and bound the wait between workloads."""
from functools import lru_cache, partial
import math
import sys
import time


_STATES = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}
HOT_STATES = frozenset({"serious", "critical"})


class ThermalTimeout(TimeoutError):
    """Thermal pressure did not recover within the allowed time."""


@lru_cache(maxsize=1)
def _darwin_reader():
    """Bind the shared NSProcessInfo object once, without caching its state."""
    from ctypes import CDLL, CFUNCTYPE, c_char_p, c_ssize_t, c_void_p

    CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
    objc = CDLL("/usr/lib/libobjc.A.dylib")
    lookup = CFUNCTYPE(c_void_p, c_char_p)
    get_class = lookup(("objc_getClass", objc))
    selector = lookup(("sel_registerName", objc))
    get_method = CFUNCTYPE(c_void_p, c_void_p, c_void_p)(("class_getInstanceMethod", objc))

    cls = get_class(b"NSProcessInfo")
    thermal = selector(b"thermalState")
    if not cls or not thermal or not get_method(cls, thermal):
        return None

    # objc_msgSend must match each method's return type (object vs NSInteger).
    send_id = CFUNCTYPE(c_void_p, c_void_p, c_void_p)(("objc_msgSend", objc))
    send_int = CFUNCTYPE(c_ssize_t, c_void_p, c_void_p)(("objc_msgSend", objc))
    info = send_id(cls, selector(b"processInfo"))
    return partial(send_int, info, thermal) if info else None


def read_state() -> str:
    """Return Apple's pressure level, or unknown if it cannot be observed."""
    if sys.platform != "darwin":
        return "unknown"
    try:
        reader = _darwin_reader()
        return _STATES.get(reader(), "unknown") if reader else "unknown"
    except Exception:
        # Optional native telemetry must not prevent a run.
        return "unknown"


def wait_until_cool(timeout, emit, *, sample=None, clock=time.monotonic,
                    sleep=time.sleep, interval=5.0) -> str:
    """Once hot, require an observed nominal or fair reading to resume."""
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError("Thermal timeout must be finite and nonnegative")
    if not math.isfinite(interval) or interval <= 0:
        raise ValueError("Thermal polling interval must be finite and positive")
    if sample is None:
        sample = read_state
    state = sample()
    if state not in HOT_STATES:
        return state

    deadline = clock() + timeout
    emit("thermal_wait", state=state)
    while state not in ("nominal", "fair"):
        remaining = deadline - clock()
        if remaining <= 0:
            emit("thermal_timeout", state=state)
            raise ThermalTimeout(f"Thermal pressure did not recover within {timeout:g}s")
        sleep(min(interval, remaining))
        state = sample()
    emit("thermal_resume", state=state)
    return state
