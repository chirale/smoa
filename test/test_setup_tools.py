"""Setup publication revalidates local evidence and protects existing files."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import installer
import setup_tools
import setup_validation
import diagnostics
import smoa
from test import test_discovery


class SetupToolsTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.launch()
        self.target = self.fixture.home / "published/mac.json"
        self.details = self.target.with_name("mac.discovery.json")
        self.config_bytes = self.fixture.cfg.read_bytes()
        self.report_bytes = self.fixture.report.read_bytes()

    def publish(self, **kwargs):
        return setup_tools.publish(self.fixture.cfg, self.fixture.report, self.target, **kwargs)

    def scaffold(self):
        self.target.parent.mkdir()
        self.target.write_text(json.dumps({
            "_setup": {"state": "awaiting_agent", "schema": "smoa-scaffold-v1"},
            "profiles": {"CHANGE_PROFILE": {"engine": "CHANGE_ENGINE"}},
        }))
        self.details.write_text(json.dumps({"kind": "smoa-scaffold-v1", "configured": False}))
        return self.target.read_bytes(), self.details.read_bytes()

    def cli(self, *arguments):
        parser = argparse.ArgumentParser()
        setup_tools.add_commands(parser.add_subparsers(dest="mode", required=True))
        args = parser.parse_args(list(map(str, arguments)))
        with contextlib.redirect_stdout(output := io.StringIO()):
            code = setup_tools.main(args)
        return code, output.getvalue()

    def test_validate_cli_json_is_structured_without_full_config_or_credentials(self):
        code, output = self.cli("validate-setup", self.fixture.cfg, "--report", self.fixture.report, "--json")
        result = json.loads(output)
        self.assertEqual(code, 0)
        self.assertTrue(result["valid"])
        self.assertEqual(result["diagnostic_code"], 0)
        self.assertFalse(result["runtime_verified"])
        for field in ("issues", "findings", "warnings"):
            self.assertEqual(result[field], [])
        for private in ("local-secret", "private-key", "profiles", str(self.fixture.home)):
            self.assertNotIn(private, output)
        self.fixture.cfg.write_text("invalid JSON")
        code, output = self.cli("validate-setup", self.fixture.cfg, "--report", self.fixture.report, "--json")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(output)["valid"])

    def test_new_publication_is_private_report_first_and_does_not_change_sources(self):
        linked = []
        original = os.link

        def link(source, destination):
            linked.append(Path(destination))
            return original(source, destination)

        with patch("setup_tools.os.link", side_effect=link):
            result = self.publish()
        self.assertTrue(result["published"], result)
        self.assertTrue(result["valid"])
        self.assertEqual(linked, [self.details, self.target])
        self.assertEqual(json.loads(self.target.read_text()), json.loads(self.config_bytes))
        self.assertEqual(json.loads(self.details.read_text()), json.loads(self.report_bytes))
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.details.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.fixture.cfg.read_bytes(), self.config_bytes)
        self.assertEqual(self.fixture.report.read_bytes(), self.report_bytes)
        self.assertFalse(list(self.target.parent.glob("*.tmp")))
        self.assertNotIn("local-secret", json.dumps(result))

    def test_publish_cli_uses_fresh_validation(self):
        self.assertTrue(setup_validation.validate(self.fixture.cfg, self.fixture.report)["valid"])
        selected = json.loads(self.report_bytes)["profiles"]["D_M5N"]["selected"]
        Path(selected).unlink()
        code, output = self.cli("publish-setup", self.fixture.cfg, "--report", self.fixture.report,
                                "--out", self.target)
        result = json.loads(output)
        self.assertEqual(code, 1)
        self.assertFalse(result["published"])
        self.assertIn("weights_missing", result["issues"])
        self.assertFalse(self.target.exists())
        self.assertFalse(self.details.exists())

    def install(self, *arguments):
        self.addCleanup(os.umask, os.umask(0o077))
        with patch("sys.argv", ["smoa.py", "install", *map(str, arguments)]), \
                patch("builtins.input", side_effect=AssertionError("Unexpected prompt")), \
                patch("discovery.discover", side_effect=AssertionError("Unexpected discovery")), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected process")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(smoa.main(), 0)
        return output.getvalue()

    def reinstall(self):
        return self.install("--from-setup", self.target, "--confirm-reinstall")

    def test_reinstall_requires_both_published_profile_and_separate_confirmation(self):
        self.assertTrue(self.publish()["published"])
        for args in (("--from-setup", self.target), ("--confirm-reinstall",)):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()) as errors, \
                    self.assertRaises(SystemExit) as stopped:
                self.install(*args)
            self.assertEqual(stopped.exception.code, 2)
            self.assertIn("--confirm-reinstall", errors.getvalue())
            self.assertIn("--from-setup", errors.getvalue())
        for path in installer.locations():
            self.assertFalse(path.exists())

    def test_reinstall_uses_active_build_and_preserves_archives_and_custom_profile(self):
        dest, wrapper = installer.locations()
        backup = dest.parent / "obsolete-backup"
        backup.mkdir(parents=True)
        dest.mkdir()
        (dest / "smoa.py").write_bytes(b"old build")
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_bytes(b"old wrapper")
        dest.rename(backup / dest.name)
        wrapper.rename(backup / wrapper.name)
        self.target = self.target.with_name("custom profile.v2.json")
        self.details = self.target.with_suffix(".discovery.json")
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        self.assertTrue(self.publish(defer_auth=True)["published"])
        before = self.target.read_bytes(), self.details.read_bytes()
        with patch("installer.install_program", wraps=installer.install_program) as install:
            self.assertIn("SMoA reinstalled", self.reinstall())
        install.assert_called_once_with(dest, wrapper, fresh=True)
        self.assertEqual(wrapper.read_bytes(), installer.launcher_body(dest))
        self.assertEqual(wrapper.stat().st_mode & 0o777, 0o700)
        self.assertEqual((dest / "smoa.py").read_bytes(), (installer.SOURCE / "smoa.py").read_bytes())
        self.assertEqual((backup / dest.name / "smoa.py").read_bytes(), b"old build")
        self.assertEqual((backup / wrapper.name).read_bytes(), b"old wrapper")
        self.assertEqual((self.target.read_bytes(), self.details.read_bytes()), before)
        self.assertFalse(installer.config_path().exists())

    def test_reinstall_revalidates_current_evidence_before_installing(self):
        self.assertTrue(self.publish()["published"])
        selected = json.loads(self.report_bytes)["profiles"]["D_M5N"]["selected"]
        Path(selected).unlink()
        with self.assertRaises(ValueError):
            self.reinstall()
        for path in installer.locations():
            self.assertFalse(path.exists())

    def test_reinstall_preserves_conflicting_wrapper_and_program(self):
        self.assertTrue(self.publish()["published"])
        dest, wrapper = installer.locations()
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_bytes(b"other command")
        with self.assertRaises(ValueError):
            self.reinstall()
        self.assertEqual(wrapper.read_bytes(), b"other command")
        self.assertFalse(dest.exists())
        wrapper.unlink()
        dest.mkdir(parents=True)
        (dest / "smoa.py").write_bytes(b"other build")
        with self.assertRaises(ValueError):
            self.reinstall()
        self.assertEqual((dest / "smoa.py").read_bytes(), b"other build")
        self.assertFalse(wrapper.exists())

    def test_reinstall_rejects_symlinked_installation_parent(self):
        self.assertTrue(self.publish()["published"])
        dest, wrapper = installer.locations()
        elsewhere = self.fixture.home / "unrelated"
        elsewhere.mkdir()
        wrapper.parent.parent.mkdir(parents=True, exist_ok=True)
        wrapper.parent.symlink_to(elsewhere, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.reinstall()
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertFalse(dest.exists())

    def test_publish_rechecks_current_routes_after_prior_success(self):
        self.assertTrue(setup_validation.validate(self.fixture.cfg, self.fixture.report)["valid"])
        self.fixture.providers["ds4"]["settings"]["baseURL"] = "http://127.0.0.1:8999/v1"
        self.fixture.update_config()
        result = self.publish()
        self.assertFalse(result["valid"])
        self.assertIn("route_missing", result["issues"])
        self.assertFalse(self.target.exists())

    def test_deferred_auth_cli_publishes_pending_report_without_claiming_access(self):
        self.fixture.providers["omlx"]["settings"]["apiKey"] = "{env:PRIVATE_UNAVAILABLE_VARIABLE}"
        self.fixture.update_config()
        report = json.loads(self.report_bytes)
        report.update(configured=False, issues=["credential_unavailable", "omlx_affected"],
                      diagnostic_code=diagnostics.encode(["credential_unavailable", "omlx_affected"]),
                      auth_missing={"X_I2M": "Credential unavailable"})
        report["profiles"]["X_I2M"]["issues"] = ["credential_unavailable"]
        self.fixture.report.write_text(json.dumps(report))
        self.assertFalse(self.publish()["published"])
        arguments = (self.fixture.cfg, "--report", self.fixture.report, "--defer-auth")
        code, output = self.cli("validate-setup", *arguments, "--json")
        self.assertEqual(code, 0, output)
        self.assertTrue(json.loads(output)["deferred_auth"])
        code, output = self.cli("publish-setup", *arguments, "--out", self.target)
        result = json.loads(output)
        self.assertEqual(code, 0, output)
        self.assertTrue(result["published"])
        self.assertTrue(result["valid"])
        self.assertFalse(result["runtime_verified"])
        self.assertNotIn("PRIVATE_UNAVAILABLE_VARIABLE", output)
        self.assertEqual(json.loads(self.details.read_text()), report)
        self.assertEqual(self.target.read_bytes(), self.config_bytes)

    def test_deferred_auth_publication_revalidates_route_structure(self):
        self.assertTrue(setup_validation.validate(self.fixture.cfg, self.fixture.report, defer_auth=True)["valid"])
        self.fixture.providers["omlx"]["settings"]["baseURL"] = "https://example.invalid/v1"
        self.fixture.update_config()
        result = self.publish(defer_auth=True)
        self.assertFalse(result["published"])
        self.assertFalse(self.target.exists())

    def test_existing_destinations_are_never_overwritten_by_default(self):
        self.target.parent.mkdir()
        for existing in (self.target, self.details):
            with self.subTest(existing=existing):
                existing.write_bytes(b"existing user file")
                result = self.publish()
                self.assertFalse(result["published"])
                self.assertEqual(existing.read_bytes(), b"existing user file")
                other = self.details if existing == self.target else self.target
                self.assertFalse(other.exists())
                existing.unlink()

    def test_scaffold_replacement_requires_flag_and_retains_private_exact_backups(self):
        original_config, original_report = self.scaffold()
        self.assertFalse(self.publish()["published"])
        self.assertEqual(self.target.read_bytes(), original_config)
        self.assertEqual(self.details.read_bytes(), original_report)
        code, output = self.cli("publish-setup", self.fixture.cfg, "--report", self.fixture.report,
                                "--out", self.target, "--replace-scaffold")
        result = json.loads(output)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["published"])
        self.assertNotIn("_setup", json.loads(self.target.read_text()))
        for key, raw in (("configuration", original_config), ("report", original_report)):
            backup = Path(result["backups"][key])
            self.assertNotIn(backup, (self.target, self.details, self.fixture.cfg, self.fixture.report))
            self.assertEqual(backup.read_bytes(), raw)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.details.stat().st_mode & 0o777, 0o600)

    def test_replace_scaffold_cannot_replace_a_complete_configuration(self):
        self.target.parent.mkdir()
        self.target.write_bytes(self.config_bytes)
        self.details.write_bytes(self.report_bytes)
        result = self.publish(replace_scaffold=True)
        self.assertFalse(result["published"])
        self.assertEqual(self.target.read_bytes(), self.config_bytes)
        self.assertEqual(self.details.read_bytes(), self.report_bytes)
        self.assertFalse(list(self.target.parent.glob("*.backup.json")))

    def test_scaffold_marker_placeholder_and_report_must_all_match(self):
        original_config, original_report = self.scaffold()
        for defect in ("marker", "placeholder", "report"):
            with self.subTest(defect=defect):
                cfg = json.loads(original_config)
                report = json.loads(original_report)
                if defect == "marker":
                    cfg["_setup"]["extra"] = True
                elif defect == "placeholder":
                    cfg = json.loads(self.config_bytes)
                    cfg["_setup"] = {"state": "awaiting_agent", "schema": "smoa-scaffold-v1"}
                else:
                    report["configured"] = True
                self.target.write_text(json.dumps(cfg))
                self.details.write_text(json.dumps(report))
                before = self.target.read_bytes(), self.details.read_bytes()
                self.assertFalse(self.publish(replace_scaffold=True)["published"])
                self.assertEqual((self.target.read_bytes(), self.details.read_bytes()), before)

    def test_partial_new_publication_removes_only_its_own_report(self):
        original = os.link

        def conflict(source, destination):
            if Path(destination) == self.target:
                self.target.write_bytes(b"created concurrently by another application")
                raise FileExistsError("synthetic conflict")
            return original(source, destination)

        with patch("setup_tools.os.link", side_effect=conflict):
            result = self.publish()
        self.assertFalse(result["published"])
        self.assertEqual(self.target.read_bytes(), b"created concurrently by another application")
        self.assertFalse(self.details.exists())
        self.assertFalse(list(self.target.parent.glob("*.tmp")))

    def test_partial_scaffold_replacement_restores_original_pair(self):
        originals = self.scaffold()
        original = os.replace
        failed = False

        def fail_second(source, destination):
            nonlocal failed
            if Path(destination) == self.target and not failed:
                failed = True
                raise OSError("synthetic write failure")
            return original(source, destination)

        with patch("setup_tools.os.replace", side_effect=fail_second):
            result = self.publish(replace_scaffold=True)
        self.assertFalse(result["published"])
        self.assertEqual((self.target.read_bytes(), self.details.read_bytes()), originals)
        self.assertEqual(len(result["backups"]), 2)
        self.assertFalse(list(self.target.parent.glob("*.tmp")))

    def test_symlinks_hardlinks_and_path_aliases_are_rejected(self):
        f = self.fixture
        config_link = f.home / "config-link.json"
        config_link.symlink_to(f.cfg)
        report_link = f.home / "report-link.json"
        report_link.symlink_to(f.report)
        hardlink = f.home / "hardlink.json"
        os.link(f.cfg, hardlink)
        directory_link = f.home / "directory-link"
        directory_link.symlink_to(f.home, target_is_directory=True)
        cases = ((f.cfg, f.report, f.cfg), (f.cfg, f.report, f.report),
                 (config_link, f.report, self.target), (f.cfg, report_link, self.target),
                 (f.cfg, f.report, hardlink), (f.cfg, f.report, directory_link / "output.json"),
                 (f.cfg, self.details, self.target))
        for config, report, target in cases:
            with self.subTest(config=config, report=report, target=target):
                result = setup_tools.publish(config, report, target, replace_scaffold=True)
                self.assertFalse(result["published"])
                self.assertEqual(f.cfg.read_bytes(), self.config_bytes)
                self.assertEqual(f.report.read_bytes(), self.report_bytes)
        self.assertFalse(self.target.exists())

    def test_source_change_after_validation_blocks_publication(self):
        original = setup_validation.load_and_validate

        def changed(config, report, **options):
            result = original(config, report, **options)
            self.fixture.cfg.write_text("concurrent edit")
            return result

        with patch("setup_tools.setup_validation.load_and_validate", side_effect=changed):
            result = self.publish()
        self.assertFalse(result["published"])
        self.assertEqual(self.fixture.cfg.read_text(), "concurrent edit")
        self.assertFalse(self.target.exists())

    def test_scaffold_changed_during_preparation_is_preserved(self):
        _, original_report = self.scaffold()
        original = setup_tools._private_file
        changed = False

        def staging(*args, **kwargs):
            nonlocal changed
            value = original(*args, **kwargs)
            if not changed:
                self.target.write_text("concurrent edit of destination")
                changed = True
            return value

        with patch("setup_tools._private_file", side_effect=staging):
            result = self.publish(replace_scaffold=True)
        self.assertFalse(result["published"])
        self.assertEqual(self.target.read_text(), "concurrent edit of destination")
        self.assertEqual(self.details.read_bytes(), original_report)

    def test_backup_missing_files_is_noop_without_creating_parent(self):
        code, output = self.cli("backup-setup", self.target)
        result = json.loads(output)
        self.assertEqual(code, 0)
        self.assertTrue(result["backed_up"])
        self.assertEqual(result["backups"], {})
        self.assertFalse(self.target.parent.exists())

    def test_backup_numbers_never_overwrite_and_preserve_invalid_json_bytes(self):
        self.target.parent.mkdir()
        raw = b"not JSON\x00\xff\n"
        self.target.write_bytes(raw)
        first = self.target.with_name("mac.json.bck")
        first.write_bytes(b"older backup")
        for number in (1, 2):
            code, output = self.cli("backup-setup", self.target)
            result = json.loads(output)
            self.assertEqual(code, 0, result)
            backup = Path(result["backups"]["configuration"])
            self.assertEqual(backup.name, f"mac.json.{number}.bck")
            self.assertEqual(backup.read_bytes(), raw)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("report", result["backups"])
        self.assertEqual(first.read_bytes(), b"older backup")
        self.assertEqual(self.target.read_bytes(), raw)
        self.assertFalse(list(self.target.parent.glob("*.tmp")))

    def test_backup_handles_report_without_config_and_rejects_symlink(self):
        self.target.parent.mkdir()
        self.details.write_bytes(b"old report")
        result = setup_tools.backup(self.target)
        self.assertTrue(result["backed_up"])
        self.assertEqual(Path(result["backups"]["report"]).read_bytes(), b"old report")
        self.assertNotIn("configuration", result["backups"])
        self.target.symlink_to(self.fixture.cfg)
        result = setup_tools.backup(self.target)
        self.assertFalse(result["backed_up"])
        self.assertEqual(result["backups"], {})
        self.assertEqual(self.fixture.cfg.read_bytes(), self.config_bytes)

    def test_backup_detects_concurrent_changes_without_changing_originals(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"original")
        create = setup_tools._numbered_backup

        def changed(path, raw):
            backup = create(path, raw)
            self.target.write_bytes(b"concurrent edit")
            return backup

        with patch("setup_tools._numbered_backup", side_effect=changed):
            result = setup_tools.backup(self.target)
        self.assertFalse(result["backed_up"])
        self.assertEqual(self.target.read_bytes(), b"concurrent edit")
        self.assertEqual(Path(result["backups"]["configuration"]).read_bytes(), b"original")

    def test_replace_existing_handles_invalid_config_without_report(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"invalid prior configuration")
        setup_tools.backup(self.target)
        code, output = self.cli("publish-setup", self.fixture.cfg, "--report", self.fixture.report,
                                "--out", self.target, "--replace-existing")
        result = json.loads(output)
        self.assertEqual(code, 0, result)
        self.assertTrue(result["published"])
        self.assertEqual(json.loads(self.target.read_text()), json.loads(self.config_bytes))
        self.assertEqual(json.loads(self.details.read_text()), json.loads(self.report_bytes))
        backup = Path(result["backups"]["configuration"])
        self.assertEqual(backup.name, "mac.json.1.bck")
        self.assertEqual(backup.read_bytes(), b"invalid prior configuration")
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_replace_existing_complete_configuration_retains_both_originals(self):
        self.target.parent.mkdir()
        self.target.write_bytes(self.config_bytes)
        self.details.write_bytes(self.report_bytes)
        result = self.publish(replace_existing=True)
        self.assertTrue(result["published"], result)
        self.assertEqual(Path(result["backups"]["configuration"]).read_bytes(), self.config_bytes)
        self.assertEqual(Path(result["backups"]["report"]).read_bytes(), self.report_bytes)

    def test_replace_existing_partial_failure_restores_report_and_missing_config(self):
        self.target.parent.mkdir()
        self.details.write_bytes(b"original report")
        link = os.link

        def fail_target(source, destination):
            if Path(destination) == self.target:
                raise OSError("synthetic publication failure")
            return link(source, destination)

        with patch("setup_tools.os.link", side_effect=fail_target):
            result = self.publish(replace_existing=True)
        self.assertFalse(result["published"])
        self.assertFalse(self.target.exists())
        self.assertEqual(self.details.read_bytes(), b"original report")

    def test_replace_existing_backup_failure_prevents_all_replacement(self):
        originals = self.scaffold()
        with patch("setup_tools._numbered_backup", side_effect=OSError("backup failed")):
            result = self.publish(replace_existing=True)
        self.assertFalse(result["published"])
        self.assertEqual((self.target.read_bytes(), self.details.read_bytes()), originals)


if __name__ == "__main__":
    unittest.main()
