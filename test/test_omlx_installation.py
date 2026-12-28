"""Synthetic installation metadata; no app, executable or shell is launched."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import omlx_installation as installation


class OmlxInstallationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "test home"
        self.home.mkdir()
        self.system_apps = self.root / "Applications"
        self.patch = patch.object(installation, "_SYSTEM_APPLICATIONS", self.system_apps)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        for name in ("subprocess.Popen", "os.system"):
            guard = patch(name, side_effect=AssertionError("Unexpected execution"))
            guard.start()
            self.addCleanup(guard.stop)

    def executable(self, path, text="#!/bin/sh\nexit 91\n", executable=True):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o700 if executable else 0o600)
        return path

    def app_cli(self, parent=None):
        return self.executable((parent or self.system_apps) / "oMLX.app/Contents/MacOS/omlx-cli")

    def shim(self, target, *, simple=False):
        # Literal fixture from upstream ShellEnvWriter.swift, independent of
        # the implementation's recognizer (including indentation from Swift).
        prefix = ["#!/bin/sh"] if simple else [
            "#!/bin/sh",
            'BOOTSTRAP="$HOME/Library/Application Support/oMLX/base-path"',
            'if [ -r "$BOOTSTRAP" ]; then',
            '    IFS= read -r OMLX_BASE_PATH < "$BOOTSTRAP" || OMLX_BASE_PATH=""',
            '    if [ -n "$OMLX_BASE_PATH" ]; then',
            "        export OMLX_BASE_PATH",
            "    fi",
            "fi",
        ]
        quoted = "'" + str(target).replace("'", "'\"'\"'") + "'"
        return self.executable(self.home / ".omlx/bin/omlx",
                               "\n".join([*prefix, f'exec {quoted} "$@"', ""]))

    def bootstrap(self, text):
        path = self.home / "Library/Application Support/oMLX/base-path"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_generic_cli_is_checked_without_execution(self):
        path = self.executable(self.home / "custom bin/omlx")
        self.assertEqual(installation.inspect_cli(path, self.home),
                         {"available": True, "cli": str(path),
                          "mounted_volume": False, "reason": None,
                          "command_path": str(path), "command_exists": True,
                          "target_path": str(path), "target_exists": True, "mount_point": None})

    def test_missing_and_nonregular_cli(self):
        for path, reason in ((self.home / "missing", "missing"),
                             (self.home, "not_regular_file")):
            with self.subTest(path=path):
                result = installation.inspect_cli(path, self.home)
                self.assertFalse(result["available"])
                self.assertIsNone(result["cli"])
                self.assertEqual(result["reason"], reason)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX executable permission bits")
    def test_nonexecutable_cli_and_shim_target(self):
        plain = self.executable(self.home / "omlx", executable=False)
        self.assertEqual(installation.inspect_cli(plain, self.home)["reason"], "not_executable")
        target = self.app_cli()
        shim = self.shim(target)
        target.chmod(0o600)
        self.assertEqual(installation.inspect_cli(shim, self.home)["reason"], "invalid_app_cli")

    def test_gui_and_disk_image_are_never_cli(self):
        for path, reason in ((self.home / "Downloads/omlx.dmg", "disk_image"),
                             (self.system_apps / "oMLX.app/Contents/MacOS/oMLX", "app_gui")):
            self.executable(path)
            result = installation.inspect_cli(path, self.home)
            self.assertFalse(result["available"])
            self.assertEqual(result["reason"], reason)

    def test_official_shim_handles_spaces_and_apostrophes(self):
        target = self.app_cli(self.home / "App's folder")
        shim = self.shim(target)
        result = installation.inspect_cli(shim, self.home)
        self.assertTrue(result["available"])
        self.assertEqual(result["cli"], str(shim))
        target.unlink()
        self.assertEqual(installation.inspect_cli(shim, self.home)["reason"], "missing_app_cli")

    def test_simple_literal_shim_and_bundled_cli_are_supported(self):
        target = self.app_cli()
        self.assertTrue(installation.inspect_cli(target, self.home)["available"])
        shim = self.shim(target, simple=True)
        self.assertTrue(installation.inspect_cli(shim, self.home)["available"])

    def test_unknown_or_dynamic_shims_are_not_trusted(self):
        target = self.app_cli()
        for script in (
            f'#!/bin/sh\ntouch /tmp/untrusted-marker\nexec \'{target}\' "$@"\n',
            '#!/bin/sh\nexec "$APP/Contents/MacOS/omlx-cli" "$@"\n',
            '#!/bin/sh\nexec "$(touch /tmp/untrusted-marker)" "$@"\n',
            '#!/bin/sh\nexec `touch /tmp/untrusted-marker` "$@"\n',
            f'#!/bin/sh\nexec \'{target}\' "$@"; touch /tmp/untrusted-marker\n',
            "#!/bin/sh\n" + "#" * (installation._TEXT_LIMIT + 1),
        ):
            with self.subTest(script=script[:90]):
                shim = self.executable(self.home / ".omlx/bin/omlx", script)
                self.assertEqual(installation.inspect_cli(shim, self.home)["reason"],
                                 "unresolved_app_shim")

    def test_known_candidates_skip_stale_shim_and_use_installed_apps(self):
        target = self.app_cli()
        user = self.app_cli(self.home / "Applications")
        shim = self.shim(self.home / "gone/oMLX.app/Contents/MacOS/omlx-cli")
        self.assertEqual(installation.cli_candidates(self.home), [str(target), str(user)])
        self.shim(target)
        self.assertEqual(installation.cli_candidates(self.home), [str(shim), str(target), str(user)])

    def test_missing_mounted_target_is_reported_as_mount_dependent(self):
        # A missing /Volumes path is sufficient evidence; no disk is mounted.
        if os.name != "posix":
            self.skipTest("Requires POSIX absolute /Volumes path semantics")
        shim = self.shim(Path("/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli"))
        result = installation.inspect_cli(shim, self.home)
        self.assertTrue(result["mounted_volume"])
        self.assertEqual(result["reason"], "missing_mount_target")
        self.assertTrue(result["command_exists"])
        self.assertFalse(result["target_exists"])
        self.assertEqual(result["mount_point"], "/Volumes/SMoA-test-unmounted")

    @unittest.skipUnless(os.name == "posix", "Requires POSIX /Volumes path semantics")
    def test_literal_forwarder_on_path_exposes_unmounted_target(self):
        target = Path("/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli")
        wrapper = self.executable(self.home / "arbitrary PATH bin/omlx",
                                  f'#!/bin/sh\nexec "{target}" "$@"\n')
        result = installation.inspect_cli(wrapper, self.home)
        self.assertEqual(result["command_path"], str(wrapper))
        self.assertTrue(result["command_exists"])
        self.assertFalse(result["available"])
        self.assertIsNone(result["cli"])
        self.assertEqual(result["target_path"], str(target))
        self.assertFalse(result["target_exists"])
        self.assertEqual(result["reason"], "missing_mount_target")
        self.assertEqual(result["mount_point"], "/Volumes/SMoA-test-unmounted")
        self.assertNotIn("dmg", result)

    def test_literal_path_forwarders_accept_only_complete_supported_scripts(self):
        target = self.app_cli()
        wrapper = self.home / "other bin/omlx"
        for quoting in (f"'{target}'", f'"{target}"'):
            with self.subTest(quoting=quoting):
                self.executable(wrapper, f'#!/bin/sh\nexec {quoting} "$@"\n')
                result = installation.inspect_cli(wrapper, self.home)
                self.assertTrue(result["available"])
                self.assertEqual(result["target_path"], str(target))
                self.assertEqual(result["cli"], str(wrapper))
        for script in (
            f'#!/bin/sh\necho extra\nexec \'{target}\' "$@"\n',
            '#!/bin/sh\nexec "$APP/Contents/MacOS/omlx-cli" "$@"\n',
            f'#!/bin/sh\nexec \'{target}\' "$@"; touch /tmp/untrusted-marker\n',
            f'#!/bin/sh\nexec \'{target}\' "$@" --extra\n',
        ):
            with self.subTest(script=script):
                self.executable(wrapper, script)
                result = installation.inspect_cli(wrapper, self.home)
                self.assertTrue(result["command_exists"])
                self.assertFalse(result["available"])
                self.assertEqual(result["reason"], "unresolved_app_shim")

    @unittest.skipUnless(os.name == "posix", "Requires POSIX /Volumes path semantics")
    def test_dangling_symlink_retains_mount_target_without_resolving_strictly(self):
        target = Path("/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli")
        link = self.home / "PATH bin/omlx"
        link.parent.mkdir()
        link.symlink_to(target)
        result = installation.inspect_cli(link, self.home)
        self.assertTrue(result["command_exists"])
        self.assertFalse(result["target_exists"])
        self.assertFalse(result["available"])
        self.assertEqual(result["target_path"], str(target))
        self.assertEqual(result["mount_point"], "/Volumes/SMoA-test-unmounted")
        self.assertEqual(result["reason"], "missing_mount_target")

    @unittest.skipUnless(os.name == "posix", "Requires POSIX /Volumes path semantics")
    def test_relative_link_chain_and_parent_symlink_preserve_missing_mount_evidence(self):
        target = Path("/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli")
        middle = self.home / "middle"
        middle.symlink_to(target)
        link = self.home / "omlx"
        link.symlink_to(Path("middle"))
        result = installation.inspect_cli(link, self.home)
        self.assertEqual(result["target_path"], str(target))
        self.assertEqual(result["reason"], "missing_mount_target")
        parent = self.home / "app"
        parent.symlink_to(target.parent, target_is_directory=True)
        result = installation.inspect_cli(parent / "omlx-cli", self.home)
        self.assertEqual(result["target_path"], str(target))
        self.assertEqual(result["reason"], "missing_mount_target")

    def test_long_symlink_chain_is_bounded(self):
        target = self.app_cli()
        for number in range(installation._LINK_LIMIT + 1):
            link = self.home / f"link-{number}"
            link.symlink_to(target)
            target = link
        self.assertFalse(installation.inspect_cli(target, self.home)["available"])

    def test_inventory_preserves_missing_candidates_and_healthy_alternatives(self):
        target = self.app_cli()
        shim = self.shim(self.home / "missing/oMLX.app/Contents/MacOS/omlx-cli")
        alternative = self.executable(self.home / "PATH/omlx")
        inventory = installation.cli_inventory(self.home, [alternative, shim, alternative])
        records = {record["command_path"]: record for record in inventory}
        self.assertEqual(len(inventory), 4)
        self.assertFalse(records[str(shim)]["available"])
        self.assertTrue(records[str(shim)]["command_exists"])
        self.assertFalse(records[str(shim)]["target_exists"])
        self.assertTrue(records[str(alternative)]["available"])
        self.assertTrue(records[str(target)]["available"])
        self.assertEqual(installation.cli_candidates(self.home), [str(target)])

    def test_symlinks_validate_target_and_reject_gui(self):
        target = self.app_cli()
        link = self.home / ".omlx/bin/omlx"
        link.parent.mkdir(parents=True)
        gui = self.executable(self.system_apps / "oMLX.app/Contents/MacOS/oMLX")
        try:
            link.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        self.assertTrue(installation.inspect_cli(link, self.home)["available"])
        self.assertTrue(installation.inspect_cli(target, self.home)["available"])
        link.unlink()
        link.symlink_to(gui)
        self.assertEqual(installation.inspect_cli(link, self.home)["reason"], "app_gui")
        gui.unlink()
        self.assertEqual(installation.inspect_cli(link, self.home)["reason"], "missing")

    def test_alias_to_unknown_shim_cannot_bypass_check(self):
        shim = self.executable(self.home / ".omlx/bin/omlx", "#!/bin/sh\nexit 91\n")
        alias = self.home / "alias"
        try:
            alias.symlink_to(shim)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        self.assertEqual(installation.inspect_cli(alias, self.home)["reason"], "unresolved_app_shim")

    def test_broken_shim_link_does_not_hide_generic_cli(self):
        shim = self.home / ".omlx/bin/omlx"
        shim.parent.mkdir(parents=True)
        try:
            shim.symlink_to(shim)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        generic = self.executable(self.home / "custom/omlx")
        self.assertTrue(installation.inspect_cli(generic, self.home)["available"])
        self.assertFalse(installation.inspect_cli(shim, self.home)["available"])

    def test_base_path_reads_literal_directory_with_spaces(self):
        target = self.home / "oMLX data"
        # The app can select a directory before creating it.
        self.bootstrap(str(target) + "\n")
        self.assertEqual(installation.base_path(self.home), target)

    def test_invalid_or_oversized_base_path_uses_default(self):
        expected = self.home / ".omlx"
        self.assertEqual(installation.base_path(self.home), expected)
        for text in ("", "relative/models", "~/models", "$HOME/models", "/$HOME/models",
                     "`touch /tmp/untrusted-marker`", str(self.home) + "\nother",
                     str(self.home) + "\0other", "/" + "a" * installation._TEXT_LIMIT):
            with self.subTest(text=text[:90]):
                self.bootstrap(text)
                self.assertEqual(installation.base_path(self.home), expected)

    def test_unreadable_bootstrap_or_shim_is_handled(self):
        target = self.app_cli()
        shim = self.shim(target)
        self.bootstrap(str(self.home / "data"))
        with patch.object(Path, "open", side_effect=PermissionError("Synthetic unreadable file")):
            self.assertEqual(installation.base_path(self.home), self.home / ".omlx")
            self.assertEqual(installation.inspect_cli(shim, self.home)["reason"],
                             "unresolved_app_shim")


if __name__ == "__main__":
    unittest.main()
