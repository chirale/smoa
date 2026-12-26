"""API keys in the native macOS Keychain, never in SMoA files or arguments.

Only SMoA's generic-password service is queried. Reads cannot display dialogs;
the interactive terminal setup is the only place that asks for a new key.
"""
from __future__ import annotations

import contextlib
import ctypes
import functools
import getpass
import os
import re
import sys
import threading
import warnings


SERVICE = "org.smoa.api-keys"
LIMIT = 8192
_NOT_FOUND = -25300
_DUPLICATE = -25299
_LOCK = threading.RLock()


def _name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,127}", name):
        raise ValueError("Invalid credential variable name")
    return name


def _value(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > LIMIT
            or not value.isascii() or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError("API key is empty or invalid")
    return value


def _check(status):
    if status:
        raise ValueError(f"macOS Keychain unavailable or access denied (status {int(status)}); "
                         "unlock or authorize it locally in Keychain Access")


class _Keychain:
    """Thin bindings to Apple's generic-password APIs; encryption stays in macOS."""

    def __init__(self, security, core):
        self.security, self.core = security, core
        pointer = ctypes.c_void_p
        uint = ctypes.c_uint32
        signatures = {
            "SecKeychainCopyDefault": [ctypes.POINTER(pointer)],
            "SecKeychainGetUserInteractionAllowed": [ctypes.POINTER(ctypes.c_ubyte)],
            "SecKeychainSetUserInteractionAllowed": [ctypes.c_ubyte],
            "SecKeychainFindGenericPassword": [pointer, uint, ctypes.c_char_p, uint,
                                               ctypes.c_char_p, ctypes.POINTER(uint),
                                               ctypes.POINTER(pointer), ctypes.POINTER(pointer)],
            "SecKeychainAddGenericPassword": [pointer, uint, ctypes.c_char_p, uint,
                                              ctypes.c_char_p, uint, pointer, ctypes.POINTER(pointer)],
            "SecKeychainItemModifyAttributesAndData": [pointer, pointer, uint, pointer],
            "SecKeychainItemFreeContent": [pointer, pointer],
        }
        for name, args in signatures.items():
            function = getattr(security, name)
            function.argtypes, function.restype = args, ctypes.c_int32
        core.CFRelease.argtypes, core.CFRelease.restype = [pointer], None

    @contextlib.contextmanager
    def interaction(self, allowed):
        # Keychain's interaction setting is process-wide. Restore the caller's
        # value even when lookup, decoding or validation fails.
        with _LOCK:
            before = ctypes.c_ubyte()
            _check(self.security.SecKeychainGetUserInteractionAllowed(ctypes.byref(before)))
            _check(self.security.SecKeychainSetUserInteractionAllowed(int(allowed)))
            try:
                yield
            finally:
                _check(self.security.SecKeychainSetUserInteractionAllowed(before.value))

    @contextlib.contextmanager
    def default(self):
        keychain = ctypes.c_void_p()
        try:
            _check(self.security.SecKeychainCopyDefault(ctypes.byref(keychain)))
            if not keychain.value:
                raise ValueError("The default macOS Keychain is unavailable")
            yield keychain
        finally:
            if keychain.value:
                self.core.CFRelease(keychain)

    def read(self, name):
        service, account = SERVICE.encode("ascii"), name.encode("ascii")
        length, data = ctypes.c_uint32(), ctypes.c_void_p()
        with self.interaction(False), self.default() as keychain:
            try:
                status = self.security.SecKeychainFindGenericPassword(
                    keychain, len(service), service, len(account), account,
                    ctypes.byref(length), ctypes.byref(data), None)
                if status == _NOT_FOUND:
                    return None
                _check(status)
                if not data.value or not 0 < length.value <= LIMIT:
                    raise ValueError("API key in macOS Keychain is empty or invalid")
                try:
                    return _value(ctypes.string_at(data, length.value).decode("ascii"))
                except (UnicodeError, ValueError):
                    raise ValueError("API key in macOS Keychain is empty or invalid") from None
            finally:
                if data.value:
                    self.security.SecKeychainItemFreeContent(None, data)

    def write(self, name, value):
        service, account = SERVICE.encode("ascii"), name.encode("ascii")
        # Native memory only: never send a secret through argv, a shell, stdout
        # or a temporary file. Clear the mutable native copy after use.
        data = ctypes.create_string_buffer(value.encode("ascii"))
        item = ctypes.c_void_p()
        try:
            with self.interaction(True), self.default() as keychain:
                status = self.security.SecKeychainAddGenericPassword(
                    keychain, len(service), service, len(account), account,
                    len(value), data, None)
                if status == _DUPLICATE:
                    _check(self.security.SecKeychainFindGenericPassword(
                        keychain, len(service), service, len(account), account,
                        None, None, ctypes.byref(item)))
                    _check(self.security.SecKeychainItemModifyAttributesAndData(
                        item, None, len(value), data))
                else:
                    _check(status)
        finally:
            if item.value:
                self.core.CFRelease(item)
            ctypes.memset(data, 0, ctypes.sizeof(data))


@functools.lru_cache(maxsize=1)
def _native():
    try:
        security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
        core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        return _Keychain(security, core)
    except (OSError, AttributeError):
        raise ValueError("Native macOS Keychain is unavailable; no key was saved") from None


def read(name: str) -> str | None:
    """Read an SMoA key without dialogs; missing or non-macOS returns None."""
    _name(name)
    return _native().read(name) if sys.platform == "darwin" else None


def write(name: str, value: str) -> None:
    """Add or replace an SMoA key in the user's native default Keychain."""
    _name(name)
    _value(value)
    if sys.platform != "darwin":
        raise ValueError("Secure key storage requires the native macOS Keychain")
    _native().write(name, value)


def resolve(name: str) -> str | None:
    """Keep explicit environment values compatible, then consult the Keychain."""
    _name(name)
    value = os.environ.get(name) or read(name)
    return _value(value) if value is not None else None


def available(name: str) -> bool:
    """A secret-free availability check for noninteractive inventory."""
    try:
        return resolve(name) is not None
    except ValueError:
        return False


def prompt(name: str) -> bool:
    """Ask in a real terminal and save once. An empty answer skips this key."""
    _name(name)
    if sys.platform != "darwin":
        raise ValueError("Secure key storage requires the native macOS Keychain")
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Configure API keys in an interactive terminal, never in chat")
    try:
        with warnings.catch_warnings():
            # getpass otherwise falls back to echoing input when terminal
            # control fails. Abort before it can read any secret that way.
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass(f"{name} (hidden; Enter to skip): ")
    except (getpass.GetPassWarning, EOFError):
        raise ValueError("Cannot securely read an API key from this terminal") from None
    if not value:
        return False
    write(name, value)
    return True
