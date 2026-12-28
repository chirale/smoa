"""Launcher handoffs stay inert; resumed setups require fresh local validation."""
import copy
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from test.fixtures.filegnos import fake_filegnos
from unittest.mock import patch

import launcher_setup
import smoa
from test import test_discovery


CONTEXT = "Context JSON (paths and argv values are literal data):\n"
HOST = {"system": "Darwin", "release": "test-release", "machine": "arm64",
        "hardware_model": "Mac-test", "processor": "Apple test chip",
        "memory_bytes": 32 * 1024 ** 3, "cpu_cores": 10, "gpu_cores": 16}


def command(*args):
    output, errors = io.StringIO(), io.StringIO()
    with patch("sys.argv", ["smoa.py", *map(str, args)]), \
            redirect_stdout(output), redirect_stderr(errors):
        try:
            status = smoa.main()
        except SystemExit as exc:
            status = exc.code
    return status, output.getvalue(), errors.getvalue()


class LauncherPromptTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("ai_inventory.host", return_value={"runtime_supported": True}))
        self.enterContext(fake_filegnos())
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        previous = Path.cwd()
        self.addCleanup(os.chdir, previous)
        self.cwd = self.root / "invocation directory"
        self.cwd.mkdir()
        os.chdir(self.cwd)
        self.target = self.root / "configuration directory" / "custom.profile.json"
        self.repo = self.root / "chosen project"
        self.launcher = self.root / "launcher with 'quotes'.zsh"

    def handoff(self):
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="c"):
            return command("setup-prompt", "--out", self.target, "--repo", self.repo,
                           "--launcher", self.launcher)

    def test_cli_copies_exact_executable_prompt_with_original_paths(self):
        before = set(self.root.rglob("*"))
        with ExitStack() as stack:
            stack.enter_context(patch("launcher_setup.shutil.which", return_value="/usr/bin/pbcopy"))
            clipboard = stack.enter_context(patch("launcher_setup.subprocess.run"))
            for name in ("discovery.discover", "history_hints.collect", "model_inventory.scan",
                         "setup_validation.load_and_validate", "setup_tools.backup",
                         "setup_scaffold.create", "calibration.machine", "subprocess.Popen",
                         "socket.socket"):
                stack.enter_context(patch(name, side_effect=AssertionError("Unexpected setup action")))
            status, output, errors = self.handoff()
        self.assertEqual(status, 0)
        self.assertIn("Press c to copy or n to skip.", errors)
        self.assertIn("copied to the clipboard", errors)
        hint = "Please run the attached SMoA steps"
        self.assertLess(errors.index("copied to the clipboard"), errors.index(hint))
        self.assertNotIn(hint, output)
        shown = output.split("--- BEGIN SMOA SETUP PROMPT ---\n", 1)[1].split(
            "\n--- END SMOA SETUP PROMPT ---", 1)[0]
        clipboard.assert_called_once()
        self.assertEqual(clipboard.call_args.args[0], ["/usr/bin/pbcopy"])
        self.assertEqual(clipboard.call_args.kwargs["input"], shown)
        self.assertFalse(clipboard.call_args.kwargs.get("shell", False))
        context = json.loads(shown.split(CONTEXT, 1)[1])
        self.assertEqual(context["working_directory"], str(self.cwd))
        self.assertEqual(context["suggested_repository"], str(self.repo))
        self.assertEqual(context["target_config"], str(self.target))
        self.assertEqual(context["target_report"], str(self.target.with_suffix(".discovery.json")))
        self.assertEqual(context["launcher_candidate"], str(self.launcher))
        self.assertIn("Paste this prompt into your preferred assistant", output)
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertFalse(self.target.parent.exists())

    def test_handoff_preserves_originating_path_without_reading_shell_startup(self):
        original = str(self.root / "original PATH with spaces")
        with patch("launcher_setup.os.get_exec_path", return_value=[original, "relative bin", "", original]), \
                patch("launcher_setup.copy_prompt", return_value=False), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected shell startup")):
            code, output, _ = self.handoff()
        self.assertEqual(code, 0)
        shown = output.split("--- BEGIN SMOA SETUP PROMPT ---\n", 1)[1].split(
            "\n--- END SMOA SETUP PROMPT ---", 1)[0]
        context = json.loads(shown.split(CONTEXT, 1)[1])
        self.assertEqual(context["path_arguments"], ["--path-dir", original,
            "--path-dir", str(self.cwd / "relative bin"), "--path-dir", str(self.cwd)])
        self.assertIn("append path_arguments to all discovery argv", shown)

    def test_missing_clipboard_exposes_the_complete_prompt_and_preserves_existing_files(self):
        self.target.parent.mkdir()
        self.target.write_bytes(b"not yet valid JSON")
        report = self.target.with_suffix(".discovery.json")
        report.write_bytes(b"old report")
        before = {path: path.read_bytes() for path in (self.target, report)}
        with patch("launcher_setup.shutil.which", return_value=None), \
                patch("launcher_setup.subprocess.run", side_effect=AssertionError("No clipboard executable")):
            status, output, errors = self.handoff()
        self.assertEqual(status, 0)
        self.assertIn("Clipboard unavailable", errors)
        self.assertNotIn("Please run the attached SMoA steps", errors)
        self.assertIn("BEGIN SMOA SETUP PROMPT", output)
        self.assertIn("END SMOA SETUP PROMPT", output)
        self.assertNotIn("copied to the clipboard", errors)
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertFalse(list(self.target.parent.glob("*.bck")))

    def test_clipboard_failure_or_timeout_keeps_a_manual_copy_available(self):
        failures = [OSError("clipboard unavailable"), subprocess.CalledProcessError(1, "pbcopy"),
                    subprocess.TimeoutExpired("pbcopy", 10)]
        for error in failures:
            with self.subTest(error=type(error).__name__), \
                    patch("launcher_setup.shutil.which", return_value="/usr/bin/pbcopy"), \
                    patch("launcher_setup.subprocess.run", side_effect=error):
                status, output, errors = self.handoff()
            self.assertEqual(status, 0)
            self.assertIn("Clipboard unavailable", errors)
            self.assertIn("END SMOA SETUP PROMPT", output)
            self.assertNotIn("copied to the clipboard", errors)
            self.assertFalse(self.target.exists())

    def test_machine_info_prints_hardware_json_without_setup_actions(self):
        with patch("calibration.machine", return_value=HOST), \
                patch("discovery.discover", side_effect=AssertionError("Unexpected discovery")), \
                patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
            status, output, errors = command("machine-info")
        self.assertEqual(status, 0)
        self.assertEqual(errors, "")
        self.assertEqual(json.loads(output), HOST)
        self.assertFalse(self.target.exists())


class LauncherValidationTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.launch()
        self.cfg = json.loads(self.fixture.cfg.read_text())
        self.report = json.loads(self.fixture.report.read_text())

    def test_valid_candidates_show_hardware_engines_and_unmeasured_roles_without_inference(self):
        self.cfg["sequence"] = {}
        self.cfg["fallbacks"] = {}
        self.fixture.cfg.write_text(json.dumps(self.cfg))
        original = self.fixture.cfg.read_bytes()
        with patch("calibration.machine", return_value=HOST), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected inference")), \
                patch("socket.socket", side_effect=AssertionError("Unexpected connection")), \
                patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
            status, output, errors = command("launcher-check", self.fixture.cfg)
        self.assertEqual(status, 0, output)
        self.assertEqual(errors, "")
        for expected in ("Mac-test", "Apple test chip", "32.0 GiB", "CPU cores: 10",
                         "GPU cores: 16", "Static validation passed", "Configured context"):
            self.assertIn(expected, output)
        for profile in self.cfg["profiles"].values():
            self.assertIn(profile["engine"], output)
            self.assertIn(profile["model"], output)
            self.assertNotIn(profile["opencode_model"], output)
        self.assertEqual(output.count("unassigned; to calibrate"),
                         len(self.cfg["profiles"]))
        self.assertNotIn("BEGIN SMOA SUPPORT PROMPT", output)
        self.assertNotIn("local-secret", output)
        self.assertEqual(self.fixture.cfg.read_bytes(), original)

    def test_missing_or_malformed_inputs_show_unavailable_card_without_hardware_probe(self):
        f = self.fixture
        originals = {f.cfg: f.cfg.read_bytes(), f.report: f.report.read_bytes()}
        for path, content in ((f.cfg, None), (f.cfg, b"invalid JSON"),
                              (f.report, None), (f.report, b"[]")):
            with self.subTest(path=path.name, content=content):
                for destination, raw in originals.items():
                    destination.write_bytes(raw)
                if content is None:
                    path.unlink()
                else:
                    path.write_bytes(content)
                with patch("calibration.machine", side_effect=AssertionError("Hardware is premature")):
                    status, output, errors = command("launcher-check", f.cfg)
                self.assertEqual(status, 1)
                self.assertEqual(errors, "")
                self.assertIn("Setup unavailable", output)
                self.assertIn("Use a new regular JSON object file", output)
                self.assertNotIn("SUPPORT PROMPT", output)
                self.assertNotIn("SETUP PROMPT", output)
                self.assertNotIn("Static validation passed", output)

    def test_a_stale_successful_report_does_not_hide_deleted_weights(self):
        selected = Path(self.report["profiles"]["D_M5N"]["selected"])
        selected.unlink()
        with patch("calibration.machine", return_value=HOST) as hardware:
            status, output, errors = command("launcher-check", self.fixture.cfg, "--json")
        self.assertEqual(status, 1)
        self.assertEqual(errors, "")
        card = json.loads(output)
        profile = next(row for row in card["profiles"] if row["alias"] == "D_M5N")
        self.assertEqual(profile["state"], "blocked")
        self.assertFalse(profile["weights"]["complete"])
        self.assertIsNone(profile["weights"]["architecture"])
        hardware.assert_called_once()
        self.assertIn("profiles.weights", output)
        self.assertNotIn("SUPPORT PROMPT", output)

    def test_quiet_returns_validity_without_hardware_collection_or_output(self):
        for valid in (True, False):
            with self.subTest(valid=valid):
                if not valid:
                    self.fixture.report.unlink()
                with patch("calibration.machine", side_effect=AssertionError("Quiet check collected hardware")), \
                        patch("launcher_setup.write_html_card", side_effect=AssertionError("Quiet check wrote HTML")), \
                        patch("system_card.build_snapshot", side_effect=AssertionError("Quiet check built a card")):
                    status, output, errors = command("launcher-check", self.fixture.cfg, "--quiet")
                self.assertEqual(status, 0 if valid else 1)
                self.assertEqual(output, "")
                self.assertEqual(errors, "")

    def test_saved_selection_uses_original_report_without_its_own_report_file(self):
        selected = self.fixture.home / "selected-config.json"
        selected.write_text(json.dumps(self.cfg))
        with patch("calibration.machine", side_effect=AssertionError("Quiet check collected hardware")):
            status, output, errors = command("launcher-check", selected, "--quiet",
                                             "--report-for", self.fixture.cfg)
        self.assertEqual((status, output, errors), (0, "", ""))
        self.assertFalse(selected.with_suffix(".discovery.json").exists())
        self.assertEqual(command("launcher-check", selected, "--quiet")[0], 1)

    def test_terminal_card_removes_controls_and_does_not_change_role_assignments(self):
        cfg, report = copy.deepcopy(self.cfg), copy.deepcopy(self.report)
        alias = next(iter(cfg["profiles"]))
        cfg["profiles"][alias]["model"] = "model\x1b[2J\rspoofed\u202e"
        cfg["profiles"][alias]["opencode_model"] = "provider/model\x07"
        report["warnings"] = ["warning\x1b[31m"]
        host = dict(HOST, processor="chip\x1b[2J")
        before = copy.deepcopy(cfg)
        with patch("calibration.machine", return_value=host):
            output = launcher_setup.technical_card(cfg, report, "config\x00.json")
        for control in ("\x1b", "\r", "\u202e", "\x07", "\x00"):
            self.assertNotIn(control, output)
        self.assertIn("saved assignments", output)
        self.assertEqual(cfg, before)

    def test_json_and_html_share_one_fresh_snapshot_without_another_discovery(self):
        weights = Path(self.report["profiles"]["X_I2M"]["selected"])
        (weights / "config.json").write_text(json.dumps({
            "model_type": "fresh-architecture", "quantization": {"bits": 6, "group_size": 64}}))
        (weights / "model.safetensors").write_bytes(b"fresh-weight-content")
        output_path = self.fixture.home / "system-card.html"
        render = launcher_setup.system_card_html.render_html
        scan = launcher_setup.setup_validation.model_inventory.scan
        with patch("calibration.machine", return_value=HOST) as hardware, \
                patch("launcher_setup.system_card_html.render_html", wraps=render) as html_render, \
                patch("setup_validation.model_inventory.scan", wraps=scan) as observed, \
                patch("discovery.discover", side_effect=AssertionError("Unexpected broad discovery")), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected inference or browser")), \
                patch("socket.socket", side_effect=AssertionError("Unexpected network")), \
                patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
            status, output, errors = command("launcher-check", self.fixture.cfg, "--json", "--html", output_path)
        self.assertEqual(status, 0, output)
        card = json.loads(output)
        hardware.assert_called_once()
        html_render.assert_called_once_with(card)
        self.assertEqual(observed.call_count, len({row["selected"] for row in self.report["profiles"].values()}))
        fresh = next(row for row in card["profiles"] if row["alias"] == "X_I2M")
        self.assertEqual(fresh["weights"]["source"], "current_validation")
        self.assertEqual(fresh["weights"]["architecture"], "fresh-architecture")
        self.assertEqual(fresh["weights"]["bytes"], len(b"fresh-weight-content"))
        self.assertIn("6-bit", fresh["weights"]["quantization_label"])
        html = output_path.read_text(encoding="utf-8")
        self.assertIn("fresh-architecture", html)
        self.assertIn(card["captured_at"], html)
        self.assertIn("Offline system card:", errors)
        self.assertNotIn("local-secret", output + errors + html)

    def test_invalid_configuration_can_export_a_card_without_claiming_success(self):
        weights = Path(self.report["profiles"]["D_M5N"]["selected"])
        weights.unlink()
        output_path = self.fixture.home / "incomplete.html"
        with patch("calibration.machine", return_value=HOST):
            status, output, errors = command("launcher-check", self.fixture.cfg, "--html", output_path)
        self.assertEqual(status, 1, output)
        self.assertEqual(errors, "")
        self.assertTrue(output_path.is_file())
        self.assertIn("Setup needs attention", output)
        self.assertNotIn("Static validation passed", output)
        self.assertIn("Setup needs attention", output_path.read_text(encoding="utf-8"))

    def test_details_and_inventory_are_explicit_views_of_the_same_evidence(self):
        with patch("calibration.machine", return_value=HOST):
            status, output, errors = command("launcher-check", self.fixture.cfg, "--details", "--inventory")
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("Executable:", output)
        self.assertIn("Metadata file:", output)
        self.assertIn("Route:", output)
        self.assertIn("Unselected inventory", output)
        self.assertIn("Gemma-4-4bit", output)

    def test_quiet_rejects_all_display_and_export_options_before_work(self):
        output_path = self.fixture.home / "should-not-exist.html"
        for extra in (("--details",), ("--inventory",), ("--json",), ("--html", output_path)):
            with self.subTest(extra=extra), \
                    patch("setup_validation.load_and_validate", side_effect=AssertionError("Unexpected validation")), \
                    patch("calibration.machine", side_effect=AssertionError("Unexpected hardware read")), \
                    self.assertRaisesRegex(ValueError, "--quiet cannot"):
                command("launcher-check", self.fixture.cfg, "--quiet", *extra)
        self.assertFalse(output_path.exists())

    def test_export_failure_preserves_json_stdout_and_returns_output_error(self):
        output_path = self.fixture.home / "existing.html"
        output_path.write_bytes(b"user-owned page")
        with patch("calibration.machine", return_value=HOST):
            status, output, errors = command("launcher-check", self.fixture.cfg, "--json", "--html", output_path)
        self.assertEqual(status, 2)
        self.assertTrue(json.loads(output)["status"]["valid"])
        self.assertIn("Could not save the system card", errors)
        self.assertEqual(output_path.read_bytes(), b"user-owned page")

    def test_json_discovery_writes_parseable_diagnostics_without_support_or_questions(self):
        alternate = self.fixture.home / "Local MLX/Inkling-2-Mini-4bit"
        alternate.mkdir()
        (alternate / "config.json").write_text('{"model_type":"demo"}')
        (alternate / "model.safetensors").write_bytes(b"fixture")
        self.fixture.providers["omlx"]["models"]["Inkling-2-Mini-4bit"] = {}
        self.fixture.update_config()
        stream = io.StringIO()
        stream.isatty = lambda: True
        for history_option in ([], ["--no-history"]):
            with self.subTest(history_option=history_option):
                self.fixture.cfg.unlink()
                self.fixture.report.unlink()
                with patch("sys.stdin", stream), \
                        patch("builtins.input", side_effect=AssertionError("Unexpected discovery question")), \
                        patch("history_hints.collect", side_effect=AssertionError("Unexpected history")):
                    status, output, errors = command("discover", "--json", *history_option,
                        "--repo", self.fixture.repo, "--models", self.fixture.home / "Local MLX",
                        "--out", self.fixture.cfg)
                self.assertIn(status, (None, 0))
                self.assertEqual(errors, "")
                data = json.loads(output)
                self.assertEqual(data, json.loads(self.fixture.report.read_text()))
                self.assertEqual(data["history_mode"], "excluded")
                self.assertIn("weights_ambiguous", data["issues"])
                self.assertNotEqual(data["diagnostic_code"], 0)
                self.assertFalse(data["configured"])
                self.assertTrue(self.fixture.cfg.is_file())
                self.assertNotIn("SUPPORT PROMPT", output)
                self.assertNotIn("Choice", output)

    def test_json_discovery_rejects_assistant_handoff_without_writing_a_scaffold(self):
        target = self.fixture.home / "new-draft.json"
        with self.assertRaisesRegex(ValueError, "--json"):
            command("discover", "--json", "--assistant-setup", "--out", target)
        self.assertFalse(target.exists())
        self.assertFalse(target.with_suffix(".discovery.json").exists())


class HtmlPublicationTest(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name).resolve()

    def test_new_and_existing_generated_card_are_published_privately(self):
        path = self.root / "nested" / "card.html"
        saved = launcher_setup.write_html_card(path, "<html>first</html>")
        self.assertEqual(saved, path)
        self.assertEqual(path.read_bytes(), launcher_setup._CARD_MARKER + b"<html>first</html>")
        launcher_setup.write_html_card(path, "<html>updated</html>")
        self.assertEqual(path.read_bytes(), launcher_setup._CARD_MARKER + b"<html>updated</html>")
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertFalse(list(path.parent.glob(".smoa-card-*.tmp")))

    def test_unrelated_output_and_protected_inputs_are_not_replaced(self):
        path = self.root / "existing.html"
        path.write_bytes(b"unrelated HTML")
        with self.assertRaisesRegex(ValueError, "not a generated"):
            launcher_setup.write_html_card(path, "replacement")
        self.assertEqual(path.read_bytes(), b"unrelated HTML")
        path.write_bytes(launcher_setup._CARD_MARKER + b"protected input")
        with self.assertRaisesRegex(ValueError, "configuration or report"):
            launcher_setup.write_html_card(path, "replacement", protected=(path,))
        self.assertTrue(path.read_bytes().endswith(b"protected input"))
        with self.assertRaisesRegex(ValueError, "extension"):
            launcher_setup.write_html_card(self.root / "config.json", "replacement")
        self.assertFalse((self.root / "config.json").exists())

    def test_protected_hardlink_cannot_be_overwritten(self):
        source = self.root / "source.json"
        source.write_bytes(launcher_setup._CARD_MARKER + b"configuration")
        target = self.root / "linked.html"
        try:
            os.link(source, target)
        except OSError as exc:
            self.skipTest(f"Hardlinks unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "configuration or report"):
            launcher_setup.write_html_card(target, "replacement", protected=(source,))
        self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_symlink_output_is_rejected_without_touching_target(self):
        source = self.root / "source.html"
        source.write_bytes(launcher_setup._CARD_MARKER + b"keep")
        target = self.root / "link.html"
        try:
            target.symlink_to(source)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "symlink"):
            launcher_setup.write_html_card(target, "replacement")
        self.assertTrue(source.read_bytes().endswith(b"keep"))

    def test_failed_replace_preserves_previous_card_and_removes_temporary(self):
        path = self.root / "card.html"
        launcher_setup.write_html_card(path, "first")
        previous = path.read_bytes()
        with patch("launcher_setup.os.replace", side_effect=OSError("Simulated replacement failure")), \
                self.assertRaises(OSError):
            launcher_setup.write_html_card(path, "second")
        self.assertEqual(path.read_bytes(), previous)
        self.assertFalse(list(self.root.glob(".smoa-card-*.tmp")))


if __name__ == "__main__":
    unittest.main()
