"""CLI lifecycle in a private home, without discovery or a Filegnos dependency."""
from contextlib import chdir, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import installer
import install_state


class InstallationStateTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.addCleanup(os.umask, os.umask(0o077))
        self.dest, self.cli = installer.locations()
        self.manifest = self.dest / install_state.MANIFEST
        self.backups = self.dest.parent / "backups"
        self.assertEqual(installer.inspect_installation().status, "absent")
        self.install()

    def install(self):
        with redirect_stderr(io.StringIO()):
            installer.install_program(self.dest, self.cli)

    def simulate_next_build(self):
        source = self.home / "other checkout"
        shutil.copytree(self.dest, source)
        (source / install_state.MANIFEST).unlink()
        (source / "models.toml").write_text("# revised model catalog\n")
        self.enterContext(patch.object(installer, "SOURCE", source))
        return source

    def test_manifest_covers_payload_and_wrapper_and_identical_install_is_a_noop(self):
        manifest = json.loads(self.manifest.read_bytes())
        self.assertEqual(manifest["version"], installer.VERSION)
        self.assertEqual(manifest["schema"], "smoa-install-v1")
        self.assertEqual(self.manifest.stat().st_mode & 0o777, 0o600)
        self.assertEqual(manifest["files"], {
            name: hashlib.sha256((self.dest / name).read_bytes()).hexdigest() for name in installer.FILES})
        self.assertEqual(manifest["build_id"], install_state.build_id(manifest["files"]))
        self.assertEqual(manifest["wrapper_sha256"], hashlib.sha256(self.cli.read_bytes()).hexdigest())
        self.assertEqual(installer.inspect_installation().status, "current")
        before = self.manifest.stat().st_ino, self.cli.stat().st_ino
        self.install()
        self.assertEqual(before, (self.manifest.stat().st_ino, self.cli.stat().st_ino))
        self.assertFalse(self.backups.exists())

    def test_install_updates_an_intact_same_version_build_and_preserves_profile(self):
        source = self.simulate_next_build()
        self.assertEqual(installer.inspect_installation().status, "update")
        original = self.manifest.read_bytes()
        profile = installer.config_path()
        profile.parent.mkdir(parents=True)
        profile.write_bytes(b"private local settings")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err, \
                patch("discovery.discover", side_effect=AssertionError):
            installer.main(SimpleNamespace(from_setup=None))
        backup, = self.backups.iterdir()
        self.assertIn(str(backup), err.getvalue())
        self.assertEqual((backup / self.dest.name / self.manifest.name).read_bytes(), original)
        self.assertEqual((backup / "smoa").read_bytes(), self.cli.read_bytes())
        self.assertNotEqual(json.loads(original)["build_id"], json.loads(self.manifest.read_bytes())["build_id"])
        self.assertEqual((source / "models.toml").read_bytes(), (self.dest / "models.toml").read_bytes())
        self.assertEqual(profile.read_bytes(), b"private local settings")
        self.assertEqual(installer.inspect_installation().status, "current")
        self.assertFalse(installer.pending_reinstall())

    def test_update_failure_after_publishing_program_rolls_back_both_paths(self):
        self.simulate_next_build()
        original = self.dest.stat().st_ino, self.cli.stat().st_ino, self.manifest.read_bytes()
        move = install_state._move

        def fail_publish(source, target):
            if target == self.cli and not source.is_relative_to(self.backups):
                raise OSError("failed to publish command")
            move(source, target)

        with patch("install_state._move", side_effect=fail_publish), self.assertRaisesRegex(OSError, "publish"):
            self.install()
        self.assertEqual(original, (self.dest.stat().st_ino, self.cli.stat().st_ino, self.manifest.read_bytes()))
        self.assertEqual(installer.inspect_installation().status, "update")

    def test_unavailable_python_is_repaired_without_executing_old_wrapper(self):
        self.cli.write_bytes(installer.launcher_body(self.dest, str(self.home / "gone/bin/python")))
        manifest = json.loads(self.manifest.read_bytes())
        manifest["wrapper_sha256"] = hashlib.sha256(self.cli.read_bytes()).hexdigest()
        self.manifest.write_text(json.dumps(manifest))
        self.assertEqual(installer.inspect_installation().status, "update")
        self.install()
        self.assertEqual(self.cli.read_bytes(), installer.launcher_body(self.dest))

    def test_legacy_pair_is_recognized_but_never_auto_upgraded(self):
        self.manifest.unlink()
        (self.dest / "install_state.py").unlink()
        state = installer.inspect_installation()
        self.assertEqual(state.status, "legacy")
        with self.assertRaisesRegex(installer.InstallConflict, "uninstall.sh --dry-run"):
            self.install()
        self.assertFalse(self.backups.exists())
        with install_state.locked():
            backup = install_state.archive(state)
            self.assertTrue(installer.pending_reinstall())
            install_state.restore(backup)
        self.assertEqual(installer.inspect_installation(), state)

    def test_missing_module_or_local_edit_prevents_update_even_with_new_source(self):
        self.simulate_next_build()
        for name in ("setup_profiles.py", "models.toml", "README.md"):
            path = self.dest / name
            before = path.read_bytes()
            if name.endswith(".py"):
                path.unlink()
            else:
                path.write_bytes(b"local edit")
            with self.subTest(name=name):
                self.assertEqual(installer.inspect_installation().status, "damaged")
                with self.assertRaises(installer.InstallConflict):
                    self.install()
                self.assertFalse(self.backups.exists())
            path.write_bytes(before)

    def test_invalid_or_redirected_manifest_never_authorizes_archive(self):
        data = json.loads(self.manifest.read_bytes())
        for contents in (b"{}", b"corrupt", json.dumps({**data, "build_id": "wrong"}).encode()):
            self.manifest.write_bytes(contents)
            self.assertFalse(installer.inspect_installation().can_archive)
        data["files"]["../../outside"] = "a" * 64
        data["build_id"] = install_state.build_id(data["files"])
        self.manifest.write_text(json.dumps(data))
        self.assertEqual(installer.inspect_installation().status, "unknown")
        with self.assertRaises(installer.InstallConflict):
            self.install()

    def test_changed_files_after_preview_or_active_directory_block_archive(self):
        state = installer.inspect_installation()
        with install_state.locked():
            with chdir(self.dest / "tools"), self.assertRaisesRegex(ValueError, "outside"):
                install_state.archive(state)
            (self.dest / "models.toml").write_bytes(b"changed after preview")
            with self.assertRaisesRegex(ValueError, "changed"):
                install_state.archive(state)
        self.assertTrue(self.cli.is_file())
        self.assertEqual((self.dest / "models.toml").read_bytes(), b"changed after preview")

    def test_fresh_install_cannot_overwrite_a_valid_older_build(self):
        self.simulate_next_build()
        with self.assertRaisesRegex(ValueError, "unused"):
            installer.install_program(self.dest, self.cli, fresh=True)
        self.assertFalse(self.backups.exists())
        self.assertEqual(installer.inspect_installation().status, "update")

    def test_backup_publication_failure_restores_both_components(self):
        state = installer.inspect_installation()
        move = install_state._move

        def fail_publish(source, target):
            if target.parent == self.backups:
                raise OSError("failed to publish backup")
            move(source, target)

        with install_state.locked(), patch("install_state._move", side_effect=fail_publish), \
                self.assertRaisesRegex(ValueError, "failed to publish backup"):
            install_state.archive(state)
        self.assertEqual(installer.inspect_installation(), state)
        self.assertEqual(list(self.backups.iterdir()), [])

    def test_active_older_version_is_archived_with_its_command_only(self):
        old = self.dest.with_name("0.3")
        shutil.copytree(self.dest, old)
        (old / install_state.MANIFEST).unlink()
        (old / "installer.py").write_text('VERSION = "0.3"\n' + 'def launcher_body(dest): pass\n')
        self.cli.write_bytes(installer.launcher_body(old))
        current = self.manifest.read_bytes()
        selected = installer.inspect_installation()
        self.assertEqual(selected.version, "0.3")
        with install_state.locked():
            saved = install_state.archive(selected)
            self.assertFalse(old.exists())
            self.assertFalse(self.cli.exists())
            self.assertEqual(self.manifest.read_bytes(), current)
            install_state.restore(saved)
        self.assertEqual(self.cli.read_bytes(), installer.launcher_body(old))
        self.assertEqual(self.manifest.read_bytes(), current)
