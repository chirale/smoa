"""Resolve one selected server's credentials at runtime, never in the setup chat."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys

import credential_probe
import credential_setup
import credential_store
import setup_tools
import setup_validation


_AUTH_FIELDS = ("auth_default", "key_env", "opencode_auth")
_NAMES = {"unsloth": "UNSLOTH_API_KEY", "omlx": "OMLX_API_KEY"}


def _validate(profile):
    engine, port = profile.get("engine"), profile.get("port")
    if engine not in credential_probe.DEFAULTS or type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("Runtime authentication requires a supported engine and local service port")
    if "auth_default" in profile and profile["auth_default"] != credential_probe.DEFAULTS[engine]:
        raise ValueError("Unsupported public authentication default")
    if profile.get("key_env") is not None:
        credential_setup._name(profile["key_env"])
    reference = profile.get("opencode_auth")
    if reference is not None:
        if (not isinstance(reference, dict) or set(reference) != {"files", "provider", "model", "port"}
                or reference.get("port") != port
                or f'{reference.get("provider")}/{reference.get("model")}' != profile.get("opencode_model")):
            raise ValueError("Credential reference does not match the selected local service")
        try:
            setup_validation._auth_reference_shape(profile)
        except (ValueError, TypeError, KeyError, OSError):
            raise ValueError("Credential reference does not match the selected local service") from None


def _resolve(profile):
    # Keep launch, management calls and OpenCode on the same credential resolver.
    from smoa import profile_key
    return profile_key(profile)


def _personal(profile, name):
    result = copy.deepcopy(profile)
    result.pop("auth_default", None)
    result.pop("opencode_auth", None)
    result["key_env"] = credential_setup._name(name)
    return result


def _public(profile):
    result = copy.deepcopy(profile)
    # A provider's literal key is unrelated to a public client placeholder.
    result.pop("opencode_auth", None)
    result["auth_default"] = credential_probe.DEFAULTS[profile["engine"]]
    return result


def _probe(profile, key):
    result = credential_probe.probe(profile["engine"], profile["port"], key)
    state = result.get("state") if isinstance(result, dict) else None
    return state if state in ("verified", "rejected", "offline", "unsupported_response") else "unsupported_response"


def _need_terminal(interactive):
    if not interactive:
        raise ValueError("Authentication needs attention for the selected service; rerun smoa serve in a terminal")


def _saved_default(profile, config):
    if config is None or any(profile.get(field) for field in _AUTH_FIELDS):
        return False
    return any(row["engine"] == profile["engine"] for row in credential_setup.read_defaults(config))


def _available_alternatives(profile):
    """Use only the selected route or its named Keychain/environment reference."""
    candidate = copy.deepcopy(profile)
    candidate.pop("auth_default", None)
    if candidate.get("opencode_auth"):
        try:
            key = _resolve(candidate)
            if key:
                yield candidate, key
        except ValueError:
            pass
    name = profile.get("key_env") or _NAMES.get(profile["engine"])
    if name:
        candidate = _personal(profile, name)
        key = credential_store.resolve(name)
        if key:
            yield candidate, key


def prepare(profile, *, config=None, interactive=None, active=False):
    """Return a secret-free effective profile; ask only about unresolved auth.

    ``active`` means the caller already established that the local port is in
    use. Reads verify access but never load models, stop or restart that server.
    Inactive public defaults retain the user's choice without claiming success.
    The caller may persist auth changes only after successful activation.
    """
    profile = copy.deepcopy(profile)
    _validate(profile)
    engine = profile["engine"]
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
    key = None
    try:
        key = _resolve(profile)
    except ValueError:
        # A missing secret may be supplied below; invalid references were
        # rejected before resolving anything or accepting terminal input.
        pass
    if engine == "dwarfstar":
        if not active or _probe(profile, key) == "verified":
            return profile
        raise ValueError("The occupied DwarfStar port did not verify as the configured local API")

    if key is None:
        alternative, key = next(_available_alternatives(profile), (None, None))
        if alternative is not None:
            profile = alternative
        elif _saved_default(profile, config) or not any(profile.get(field) for field in _AUTH_FIELDS) and engine == "omlx":
            profile = _public(profile)
            key = credential_probe.DEFAULTS[engine]

    state = _probe(profile, key) if active and key is not None else None
    if key is not None and (not active or state == "verified"):
        return profile
    if state in ("offline", "unsupported_response"):
        raise ValueError("The occupied port did not verify as the configured local API; check its service and version")

    # A chosen public placeholder can be rejected while a stored, matching
    # personal credential is already sufficient. Do not ask for it again.
    if state == "rejected":
        tried = {key}
        for alternative, other_key in _available_alternatives(profile):
            if other_key in tried:
                continue
            tried.add(other_key)
            other_state = _probe(alternative, other_key)
            if other_state == "verified":
                return alternative
            if other_state != "rejected":
                raise ValueError("The occupied port did not verify as the configured local API")

    if active and key is None:
        candidate = _public(profile)
        public_state = _probe(candidate, credential_probe.DEFAULTS[engine])
        if public_state == "verified":
            return candidate
        if public_state != "rejected":
            raise ValueError("The occupied port did not verify as the configured local API")
        state = "rejected"

    _need_terminal(interactive)
    name = credential_setup._name(profile.get("key_env") or _NAMES[engine])
    if state != "rejected":
        print(f"Authentication for {credential_setup._LABELS[engine]} is not configured.\n"
              f"  1) Use keyless access ({credential_probe.DEFAULTS[engine]})\n"
              "  2) Enter a personal API key (hidden; saved in macOS Keychain)\n"
              + credential_probe.CONDITIONS[engine], file=sys.stderr)
        print("Choose 1 or 2 (Enter cancels) > ", end="", file=sys.stderr, flush=True)
        answer = credential_setup._answer()
        if answer == "1":
            return _public(profile)
        if answer != "2":
            raise ValueError("Authentication setup cancelled")
    else:
        print(f"API access was rejected for {credential_setup._LABELS[engine]} on port {profile['port']}. "
              "Enter a valid personal key for this service (Unsloth needs full access).", file=sys.stderr)
        if name in os.environ:
            raise ValueError("The configured environment credential was rejected; update or unset its variable locally before retrying")
    if not credential_store.prompt(name):
        raise ValueError("No personal API key was saved; server authentication is unchanged")
    result = _personal(profile, name)
    key = _resolve(result)
    if not key:
        raise ValueError("The personal API key is unavailable after local storage")
    if active and _probe(result, key) != "verified":
        raise ValueError("The saved personal key did not verify access to this local service; configuration is unchanged")
    return result


def persist(config, alias, original_profile, effective_profile):
    """Atomically save only changed auth references after successful service use."""
    _validate(effective_profile)
    if any(effective_profile.get(key) != original_profile.get(key)
           for key in ("engine", "port", "opencode_model")):
        raise ValueError("Authentication updates must remain bound to the same local service")
    original_auth = {key: original_profile[key] for key in _AUTH_FIELDS if key in original_profile}
    effective_auth = {key: effective_profile[key] for key in _AUTH_FIELDS if key in effective_profile}
    if original_auth == effective_auth:
        return None
    path = Path(config).expanduser().absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError("Authentication updates require a direct regular configuration path")
    raw, identity = setup_tools._snapshot(path)
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=setup_tools._unique)
        current = data["profiles"][alias]
        if not isinstance(current, dict) or current != original_profile:
            raise ValueError
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise ValueError("The selected configuration changed; retry before saving authentication references") from None
    for key in _AUTH_FIELDS:
        current.pop(key, None)
    current.update(copy.deepcopy(effective_auth))
    payload = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    staged, staged_identity = setup_tools._private_file(path.parent, ".smoa-auth-", ".tmp", payload)
    try:
        setup_tools._require_same(path, identity)
        backup = setup_tools._numbered_backup(path, raw)
        setup_tools._require_same(path, identity)
        setup_tools._require_same(staged, staged_identity)
        os.replace(staged, path)
        return backup
    finally:
        setup_tools._remove_owned(staged, staged_identity)
