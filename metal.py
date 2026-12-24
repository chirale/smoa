"""Conservative Metal execution checks; configuration is not runtime evidence."""
from __future__ import annotations

from pathlib import Path
import platform
import re


class BackendUnverified(RuntimeError):
    pass


def require_host():
    if platform.system() != "Darwin" or platform.machine().lower() not in {"arm64", "aarch64"}:
        raise RuntimeError("Real inference currently requires macOS on Apple Silicon with Metal. "
                           "Discovery and the simulated demo remain available on other platforms.")


def validate_profile(profile):
    if profile.get("backend", "metal") != "metal":
        raise ValueError("Only backend='metal' is supported for real inference")
    args = [str(x).lower() for x in profile.get("start", [])]
    if any(x in {"--cpu", "--cuda", "--rocm"} for x in args):
        raise ValueError("A Metal profile cannot request a CPU, CUDA or ROCm backend")
    for i, arg in enumerate(args):
        if arg.startswith("--backend=") and arg != "--backend=metal":
            raise ValueError("A Metal profile cannot request another backend")
        if arg == "--backend" and (i + 1 == len(args) or args[i + 1] != "metal"):
            raise ValueError("A Metal profile cannot request another backend")


def evidence(profile, log, *, api=None):
    """Inspect bounded startup logs. Never treat a generic mention of Metal as proof.

    DwarfStar's context-buffer message identifies the selected backend. llama.cpp
    must report a Metal model buffer AND positive layer offload (Studio GGUF).
    New or silent versions deliberately remain unknown. MLX availability alone
    is insufficient: an engine can also load models through another backend.
    """
    validate_profile(profile)
    try:
        with Path(log).open("rb") as stream:
            data = stream.read(1024 * 1024)
            stream.seek(max(0, Path(log).stat().st_size - 1024 * 1024))
            data += b"\n" + stream.read(1024 * 1024)
        text = data.decode("utf-8", "replace")
    except OSError:
        text = ""
    if api is not None:
        # /v1/models is already required by activation. Optional backend fields
        # count only when actually returned for the requested loaded model.
        catalog = api(profile, "/v1/models", 3)
        rows = catalog.get("data", []) if isinstance(catalog, dict) else []
        targets = [row for row in rows if isinstance(row, dict) and row.get("id") == profile.get("model")]
        if len(targets) == 1 and targets[0].get("loaded") is True:
            reported = {str(targets[0][key]).lower() for key in ("backend", "device")
                        if key in targets[0] and isinstance(targets[0][key], str)}
            nonmetal = reported & {"cpu", "cuda", "rocm"}
            if nonmetal:
                return {"backend": sorted(nonmetal)[0], "verified": False, "source": "model-catalog"}
            if "metal" in reported:
                return {"backend": "metal", "verified": True, "source": "model-catalog"}
    engine = profile.get("engine")
    if engine == "dwarfstar":
        matches = re.findall(r"ds4-server: context buffers[^\r\n]*\bbackend=(\w+)", text)
        if matches:
            actual = matches[-1].lower()
            return {"backend": actual, "verified": actual == "metal",
                    "source": "dwarfstar-context-buffers"}
    if engine == "unsloth":
        offloads = re.findall(r"offloaded (\d+)/(\d+) layers to GPU", text)
        buffers = re.findall(r"\bMetal(?:_Mapped)?\s+model buffer size\s*=\s*(\d+(?:\.\d+)?) MiB", text)
        if offloads and buffers and int(offloads[-1][0]) > 0 and float(buffers[-1]) > 0:
            return {"backend": "metal", "verified": True, "source": "llama.cpp-layer-offload",
                    "offloaded_layers": int(offloads[-1][0]), "total_layers": int(offloads[-1][1])}
    return {"backend": "unknown", "verified": False, "source": None}


def verify(profile, log, *, strict=True, api=None):
    result = evidence(profile, log, api=api)
    if strict and result["backend"] not in {"metal", "unknown"}:
        raise BackendUnverified("The managed service reports a non-Metal backend")
    if strict and not result["verified"]:
        raise BackendUnverified("The managed service did not provide recognized Metal runtime evidence. "
                                "See its server log; this engine/version is not yet verified.")
    return result
