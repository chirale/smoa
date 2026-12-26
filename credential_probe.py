"""Bounded, read-only authentication checks against an already-running local server."""
from __future__ import annotations

import http.client
import json
import time

import credential_store


DEFAULTS = {"unsloth": "not-needed", "omlx": "omlx", "dwarfstar": "dsv4-local"}
SOURCES = {
    "unsloth": "https://github.com/unslothai/unsloth/blob/main/studio/backend/utils/keyless_api_access.py",
    "omlx": "https://github.com/jundot/omlx/blob/main/omlx/integrations/base.py",
    "dwarfstar": "https://github.com/antirez/ds4/blob/main/docs/CLIENTS.md",
}
CONDITIONS = {
    "unsloth": "No default password: 'not-needed' is a public client placeholder. Requires Keyless API Access with full scope on loopback for SMoA management calls; keyless access is off by default.",
    "omlx": "Server default: no API key on loopback. 'omlx' is only a public client placeholder; a configured server key is not replaced by it.",
    "dwarfstar": "Public client placeholder; ds4-server itself does not require an API key.",
}
_ENDPOINTS = {
    "unsloth": ("/api/inference/status", "/v1/models"),
    "omlx": ("/v1/models/status", "/v1/models"),
    "dwarfstar": ("/v1/models",),
}
_TIMEOUT = 2.0
_BODY_LIMIT = 64 * 1024


def _models(value):
    return isinstance(value, list) and all(
        isinstance(row, dict) and isinstance(row.get("id"), str) and bool(row["id"].strip())
        for row in value)


def _supported(engine, endpoint, data):
    if not isinstance(data, dict) or data.get("error"):
        return False
    if endpoint == "/v1/models":
        return _models(data.get("data"))
    if engine == "omlx":
        models = data.get("models")
        return _models(models) and all(
            type(row.get("loaded")) is bool and type(row.get("is_loading")) is bool
            for row in models)
    names = ("model_identifier", "active_model")
    return any(name in data for name in names) and all(
        data[name] is None or isinstance(data[name], str) for name in names if name in data)


def _read(connection, response, deadline):
    chunks, size = [], 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        if connection.sock is not None:
            connection.sock.settimeout(remaining)
        chunk = response.read1(min(8192, _BODY_LIMIT + 1 - size))
        size += len(chunk)
        if size > _BODY_LIMIT:
            raise ValueError
        if not chunk:
            break
        chunks.append(chunk)
    return json.loads(b"".join(chunks))


def probe(engine, port, key=None):
    """Return only allowlisted status data; never return a key, response body or exception."""
    if engine not in _ENDPOINTS:
        raise ValueError("Unsupported credential probe engine")
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Credential probe requires a local service port from 1024 to 65535")
    if key is not None and (
            not isinstance(key, str) or not key.strip() or len(key) > 8192 or not key.isascii()
            or any(ord(char) < 32 or ord(char) == 127 for char in key)):
        raise ValueError("Invalid credential for local probe")
    headers = {"Accept": "application/json"}
    if key is not None:
        headers["Authorization"] = "Bearer " + key
    result = {"engine": engine, "port": port, "state": "verified", "endpoints": []}
    for endpoint in _ENDPOINTS[engine]:
        row = {"endpoint": endpoint, "status": None, "state": "offline"}
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=_TIMEOUT)
        try:
            deadline = time.monotonic() + _TIMEOUT
            connection.request("GET", endpoint, headers=headers)
            response = connection.getresponse()
            status = response.status
            row["status"] = status if type(status) is int and 100 <= status <= 599 else None
            if status in (401, 403):
                row["state"] = "rejected"
            elif status != 200:
                row["state"] = "unsupported_response"
            else:
                media = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                if media != "application/json":
                    row["state"] = "unsupported_response"
                else:
                    data = _read(connection, response, deadline)
                    row["state"] = "verified" if _supported(engine, endpoint, data) else "unsupported_response"
        except (OSError, TimeoutError):
            row["state"] = "offline"
        except (http.client.HTTPException, ValueError, UnicodeError, RecursionError):
            row["state"] = "unsupported_response"
        finally:
            connection.close()
        result["endpoints"].append(row)
        if row["state"] != "verified":
            result["state"] = row["state"]
            break
    return result


def add_command(subparsers):
    command = subparsers.add_parser("credential-probe", help="Check an active local service without loading or generating")
    command.add_argument("--engine", choices=tuple(DEFAULTS), required=True)
    command.add_argument("--port", type=int, required=True)
    group = command.add_mutually_exclusive_group()
    group.add_argument("--default", action="store_true", help="Test the documented public placeholder for this engine")
    group.add_argument("--key-env", help="Resolve this variable from the environment or macOS Keychain")


def main(args):
    key = DEFAULTS[args.engine] if args.default else None
    if args.key_env:
        key = credential_store.resolve(args.key_env)
        if key is None:
            raise ValueError("Credential unavailable; run smoa credentials in a terminal")
    result = probe(args.engine, args.port, key)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["state"] == "verified" else 1
