"""Synthetic keys and mocked native APIs; never touch a real user Keychain."""
import ctypes
import getpass
import os
import unittest
import warnings
from unittest.mock import Mock, patch

import credential_store as store


class CredentialStoreTest(unittest.TestCase):
    def setUp(self):
        def start(context):
            value = context.start()
            self.addCleanup(context.stop)
            return value
        start(patch.dict(os.environ, {}, clear=True))
        start(patch.object(store.sys, "platform", "darwin"))
        self.native = start(patch.object(store, "_native")).return_value
        self.native.read.return_value = "synthetic-key"

    def test_environment_precedence_and_no_global_export(self):
        os.environ["OMLX_API_KEY"] = "explicit-key"
        self.assertEqual(store.resolve("OMLX_API_KEY"), "explicit-key")
        self.native.read.assert_not_called()
        del os.environ["OMLX_API_KEY"]
        self.assertEqual(store.resolve("OMLX_API_KEY"), "synthetic-key")
        self.assertNotIn("OMLX_API_KEY", os.environ)

    def test_empty_environment_uses_keychain_but_invalid_one_fails(self):
        os.environ["OMLX_API_KEY"] = ""
        self.assertEqual(store.resolve("OMLX_API_KEY"), "synthetic-key")
        os.environ["OMLX_API_KEY"] = "synthetic-key\n"
        with self.assertRaisesRegex(ValueError, "empty or invalid"):
            store.resolve("OMLX_API_KEY")

    def test_missing_and_inaccessible_keys_are_not_available(self):
        self.native.read.return_value = None
        self.assertIsNone(store.resolve("OMLX_API_KEY"))
        self.assertFalse(store.available("OMLX_API_KEY"))
        self.native.read.side_effect = ValueError("macOS Keychain unavailable")
        self.assertFalse(store.available("OMLX_API_KEY"))
        with self.assertRaisesRegex(ValueError, "Keychain unavailable"):
            store.read("OMLX_API_KEY")

    def test_other_platforms_do_not_load_native_or_save_plaintext(self):
        with patch.object(store.sys, "platform", "win32"):
            self.assertIsNone(store.read("OMLX_API_KEY"))
            with self.assertRaisesRegex(ValueError, "native macOS Keychain"):
                store.write("OMLX_API_KEY", "synthetic-key")
        self.native.read.assert_not_called()
        self.native.write.assert_not_called()

    def test_invalid_names_and_values_never_reach_native_store(self):
        for name in ("", "BAD-NAME", "KEY\n", "A" * 129, None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                store.write(name, "synthetic-key")
        for value in ("", "   ", "synthetic\nkey", "bad\0key", "caf\xe9", "X" * 8193, None):
            with self.subTest(length=len(value) if value else 0), self.assertRaises(ValueError) as error:
                store.write("OMLX_API_KEY", value)
            self.assertEqual(str(error.exception), "API key is empty or invalid")
        self.native.write.assert_not_called()
        store.write("OMLX_API_KEY", "X" * 8192)
        self.native.write.assert_called_once()

    def test_terminal_input_is_hidden_and_saved_without_printing(self):
        with patch.object(store.sys.stdin, "isatty", return_value=True), \
                patch.object(store.sys.stderr, "isatty", return_value=True), \
                patch.object(store.getpass, "getpass", return_value="synthetic-key") as ask, \
                patch("builtins.print") as output:
            self.assertTrue(store.prompt("OMLX_API_KEY"))
        self.native.write.assert_called_once_with("OMLX_API_KEY", "synthetic-key")
        self.assertNotIn("synthetic-key", ask.call_args.args[0])
        output.assert_not_called()

    def test_prompt_skip_and_echo_fallback_do_not_save(self):
        with patch.object(store.sys.stdin, "isatty", return_value=True), \
                patch.object(store.sys.stderr, "isatty", return_value=True), \
                patch.object(store.getpass, "getpass", return_value="") as ask:
            self.assertFalse(store.prompt("OMLX_API_KEY"))
            ask.side_effect = lambda _: warnings.warn("Cannot control echo", getpass.GetPassWarning)
            with self.assertRaisesRegex(ValueError, "Cannot securely read"):
                store.prompt("OMLX_API_KEY")
        self.native.write.assert_not_called()

    def test_prompt_refuses_redirected_input(self):
        with patch.object(store.sys.stdin, "isatty", return_value=False), \
                patch.object(store.getpass, "getpass") as ask:
            with self.assertRaisesRegex(ValueError, "interactive terminal"):
                store.prompt("OMLX_API_KEY")
        ask.assert_not_called()


class NativeKeychainTest(unittest.TestCase):
    def setUp(self):
        self.security, self.core = Mock(), Mock()
        self.keychain = store._Keychain(self.security, self.core)
        self.security.SecKeychainGetUserInteractionAllowed.side_effect = self.interaction_state
        self.security.SecKeychainSetUserInteractionAllowed.return_value = 0
        self.security.SecKeychainCopyDefault.side_effect = self.default_keychain
        self.security.SecKeychainItemFreeContent.return_value = 0
        self.security.SecKeychainAddGenericPassword.return_value = 0
        self.security.SecKeychainItemModifyAttributesAndData.return_value = 0
        self.payload = ctypes.create_string_buffer(b"synthetic-private-key")
        self.security.SecKeychainFindGenericPassword.side_effect = self.find_key

    @staticmethod
    def assign(pointer, kind, value):
        ctypes.cast(pointer, ctypes.POINTER(kind))[0] = value

    def interaction_state(self, pointer):
        self.assign(pointer, ctypes.c_ubyte, 1)
        return 0

    def default_keychain(self, pointer):
        self.assign(pointer, ctypes.c_void_p, 101)
        return 0

    def find_key(self, keychain, service_length, service, account_length, account, length, data, item):
        self.assertEqual(keychain.value, 101)
        self.assertEqual(service[:service_length], b"org.smoa.api-keys")
        self.assertEqual(account[:account_length], b"OMLX_API_KEY")
        if length:
            self.assign(length, ctypes.c_uint32, len(self.payload.value))
        if data:
            self.assign(data, ctypes.c_void_p, ctypes.addressof(self.payload))
        if item:
            self.assign(item, ctypes.c_void_p, 202)
        return 0

    def test_read_frees_native_memory_and_restores_interaction(self):
        self.assertEqual(self.keychain.read("OMLX_API_KEY"), "synthetic-private-key")
        self.assertEqual([call.args[0] for call in
                          self.security.SecKeychainSetUserInteractionAllowed.call_args_list], [0, 1])
        self.security.SecKeychainItemFreeContent.assert_called_once()
        self.assertEqual(self.core.CFRelease.call_args.args[0].value, 101)

    def test_locked_or_denied_keychain_never_prompts_or_exposes_data(self):
        self.security.SecKeychainFindGenericPassword.side_effect = None
        self.security.SecKeychainFindGenericPassword.return_value = -25308
        with self.assertRaisesRegex(ValueError, "status -25308") as error:
            self.keychain.read("OMLX_API_KEY")
        self.assertNotIn("synthetic-private-key", str(error.exception))
        self.assertEqual([call.args[0] for call in
                          self.security.SecKeychainSetUserInteractionAllowed.call_args_list], [0, 1])
        self.security.SecKeychainItemFreeContent.assert_not_called()

    def test_missing_key_returns_none(self):
        self.security.SecKeychainFindGenericPassword.side_effect = None
        self.security.SecKeychainFindGenericPassword.return_value = store._NOT_FOUND
        self.assertIsNone(self.keychain.read("OMLX_API_KEY"))
        self.security.SecKeychainItemFreeContent.assert_not_called()

    def test_invalid_native_bytes_are_freed_without_being_reported(self):
        self.payload = ctypes.create_string_buffer(b"synthetic-private-key\xff")
        with self.assertRaisesRegex(ValueError, "empty or invalid") as error:
            self.keychain.read("OMLX_API_KEY")
        self.assertNotIn("synthetic-private-key", str(error.exception))
        self.security.SecKeychainItemFreeContent.assert_called_once()
        self.core.CFRelease.assert_called_once()

    def test_oversized_result_is_not_copied(self):
        def find(*args):
            self.find_key(*args)
            self.assign(args[5], ctypes.c_uint32, 8193)
            return 0
        self.security.SecKeychainFindGenericPassword.side_effect = find
        with patch.object(store.ctypes, "string_at") as copy:
            with self.assertRaisesRegex(ValueError, "empty or invalid"):
                self.keychain.read("OMLX_API_KEY")
        copy.assert_not_called()
        self.security.SecKeychainItemFreeContent.assert_called_once()

    def test_add_and_rotation_use_native_memory_then_clear_copy(self):
        native_values = []

        def add(*args):
            native_values.append(ctypes.string_at(args[6], args[5]))
            return 0

        self.security.SecKeychainAddGenericPassword.side_effect = add
        self.keychain.write("OMLX_API_KEY", "synthetic-new-key")
        self.assertEqual(native_values, [b"synthetic-new-key"])
        args = self.security.SecKeychainAddGenericPassword.call_args.args
        self.assertEqual(ctypes.string_at(args[6], args[5]), b"\0" * args[5])
        self.security.SecKeychainFindGenericPassword.assert_not_called()

        self.security.SecKeychainAddGenericPassword.side_effect = None
        self.security.SecKeychainAddGenericPassword.return_value = store._DUPLICATE
        self.keychain.write("OMLX_API_KEY", "synthetic-replacement")
        args = self.security.SecKeychainItemModifyAttributesAndData.call_args.args
        self.assertEqual(args[0].value, 202)
        self.assertEqual(ctypes.string_at(args[3], args[2]), b"\0" * args[2])
        self.assertIn(202, [call.args[0].value for call in self.core.CFRelease.call_args_list])

    def test_failed_update_preserves_item_and_frees_reference(self):
        self.security.SecKeychainAddGenericPassword.return_value = store._DUPLICATE
        self.security.SecKeychainItemModifyAttributesAndData.return_value = -25293
        with self.assertRaisesRegex(ValueError, "access denied"):
            self.keychain.write("OMLX_API_KEY", "synthetic-replacement")
        args = self.security.SecKeychainItemModifyAttributesAndData.call_args.args
        self.assertEqual(ctypes.string_at(args[3], args[2]), b"\0" * args[2])
        self.assertIn(202, [call.args[0].value for call in self.core.CFRelease.call_args_list])


if __name__ == "__main__":
    unittest.main()
