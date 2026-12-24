"""Launcher flow with a fake SMoA executable; no downloads or inference.

Host/TTY guards are bypassed in the temporary test copy. Use zsh when available,
otherwise bash for the shared shell syntax (including Git Bash on Windows).
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SHELL = shutil.which("zsh") or shutil.which("bash")
if os.name == "nt":
    git_bash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
    SHELL = str(git_bash) if git_bash.is_file() else None


def shell_path(path):
    value = Path(path).resolve().as_posix()
    return "/" + value[0].lower() + value[2:] if os.name == "nt" else value


@unittest.skipUnless(SHELL, "Requires zsh or bash")
class LauncherTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.home = root / "test home"
        self.config = self.home / ".config/smoa/mac.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"cycles": 2}\n')
        self.log = self.home / "calls"
        self.script = root / "launcher.sh"
        source = Path(__file__).with_name("smoa.zsh").read_text(encoding="utf-8")
        source = source.replace("[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]]", "true")
        source = source.replace("[[ -t 0 && -t 1 ]]", "true")
        self.script.write_bytes(source.encode("utf-8"))
        command = self.home / ".local/bin/smoa"
        self.command = command
        command.parent.mkdir(parents=True)
        command.write_bytes(b'''#!/bin/sh
set -eu
printf '%s\\n' "$1" >> "$HOME/calls"
if [ "$1" = benchmark ]; then
    printf '%s\\n' "$2" > "$HOME/benchmark-config"
    [ ! -f "$HOME/fail-benchmark" ] || exit 7
    mkdir -p "$4"
    [ ! -f "$HOME/unconfirmed" ] || exit 0
    cp "$2" "$4/selected-config.json"
elif [ "$1" = diagnose ]; then
    [ ! -f "$HOME/fail-diagnose" ] || exit 2
    printf '%s\\n' "$2" > "$HOME/diagnosed-config"
    printf 'SMoA diagnostic code: 1000032768\\n'
elif [ "$1" = discover ]; then
    if [ "${2:-}" = --assistant-setup ]; then
        printf 'BEGIN SMOA SETUP PROMPT\\n'
        exit 0
    fi
    [ ! -f "$HOME/cancel-discovery" ] || exit 0
    mkdir -p "$(dirname "$3")"
    printf '{"cycles": 2}\\n' > "$3"
    [ ! -f "$HOME/fail-discovery" ] || exit 7
    if [ -f "$HOME/incomplete-discovery" ]; then
        printf '{"model": "CHANGE_MODEL"}\\n' > "$3"
        printf 'SMoA diagnostic code: 1008392832\\n'
    fi
    printf '{}\\n' > "${3%.json}.discovery.json"
    if [ -f "$HOME/scaffold-discovery" ]; then
        printf '{"_setup": {"schema": "smoa-scaffold-v1", "state": "awaiting_agent"}, "model": "CHANGE_MODEL"}\\n' > "$3"
        printf 'BEGIN SMOA SETUP PROMPT\\n'
    fi
else
    [ "$3" = --prompt-file ] && [ "$4" = - ]
    cat > "$HOME/received-prompt"
fi
''')
        command.chmod(0o700)
        self.env = dict(os.environ, HOME=shell_path(self.home))

    def checkout(self):
        source = self.script.with_name("smoa.py")
        source.write_bytes(self.command.read_bytes())
        active = self.home / "active environment/bin"
        active.mkdir(parents=True)
        python = active / "python3"
        python.write_bytes(b'''#!/bin/sh
set -eu
if [ "$1" = -c ]; then
    case "$2" in *sys.executable*) printf '%s\\n' "$0" ;; esac
    exit 0
fi
exec /bin/sh "$@"
''')
        python.chmod(0o700)
        self.env["PATH"] = shell_path(active) + os.pathsep + self.env.get("PATH", "")
        return active, python

    def launch(self, *args, success=True, input_text="Fix the bug\n"):
        result = subprocess.run([SHELL, shell_path(self.script), *args],
                                input=input_text.encode("utf-8"), capture_output=True,
                                env=self.env, timeout=15)
        # Feed terminal-style LF on Windows too; text mode would send CRLF,
        # making a shell read receive "yes\r" instead of the simulated answer.
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout

    def calls(self):
        return self.log.read_text().splitlines()

    def test_scaffold_handoff_stops_before_calibration(self):
        self.config.unlink()
        self.checkout()
        (self.home / "scaffold-discovery").touch()
        stdout = self.launch()
        self.assertEqual(self.calls(), ["discover"])
        self.assertIn("BEGIN SMOA SETUP PROMPT", stdout)
        self.assertIn("Environment ready", stdout)
        self.assertNotIn("Initial prompt >", stdout)

    def test_existing_scaffold_reprints_handoff_and_preserves_it(self):
        draft = '{"_setup": {"schema": "smoa-scaffold-v1", "state": "awaiting_agent"}, "model": "CHANGE_MODEL"}'
        self.config.write_text(draft)
        stdout = self.launch()
        self.assertEqual(self.calls(), ["discover"])
        self.assertEqual(self.config.read_text(), draft)
        self.assertIn("BEGIN SMOA SETUP PROMPT", stdout)
        self.assertNotIn("Rediscover and replace", stdout)

    def test_recovery_handoff_keeps_existing_draft_until_agent_finishes(self):
        draft = '{"model": "CHANGE_OLD_MODEL"}'
        self.config.write_text(draft)
        (self.home / "scaffold-discovery").touch()
        stdout = self.launch(input_text="yes\n")
        self.assertEqual(self.calls(), ["diagnose", "discover"])
        self.assertEqual(self.config.read_text(), draft)
        self.assertIn("Assistant setup is pending", stdout)

    def test_first_launch_then_reuse(self):
        self.assertIn("first launch", self.launch())
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "run"])
        self.assertEqual((self.home / "received-prompt").read_text(), "Fix the bug\n")

    def test_changed_config_and_explicit_recalibration(self):
        self.launch()
        self.config.write_text('{"cycles": 3}\n')
        self.assertIn("configuration changed", self.launch())
        self.assertIn("recalibration requested", self.launch("--recalibrate"))
        self.assertEqual(self.calls(), ["benchmark", "run"] * 3)

    def test_missing_selected_file_restarts_setup(self):
        self.launch()
        pointer = Path(str(self.config) + ".launcher-selected").read_text().strip()
        selected = Path(pointer)
        if os.name == "nt":
            selected = Path(pointer[1] + ":" + pointer[2:])
        selected.unlink()
        self.assertIn("saved setup missing", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run"] * 2)

    def test_unconfirmed_setup_is_not_saved(self):
        (self.home / "unconfirmed").touch()
        self.launch(success=False)
        self.assertFalse(Path(str(self.config) + ".launcher-selected").exists())
        self.assertEqual(self.calls(), ["benchmark"])

    def test_failed_recalibration_preserves_previous_selection(self):
        self.launch()
        marker = Path(str(self.config) + ".launcher-selected")
        before = marker.read_bytes()
        (self.home / "fail-benchmark").touch()
        self.launch("--recalibrate", success=False)
        self.assertEqual(marker.read_bytes(), before)
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "benchmark", "run"])

    def test_custom_configuration_has_separate_selection(self):
        self.launch()
        other = self.home / "other config.json"
        other.write_text('{}\n')
        self.assertIn("first launch", self.launch(shell_path(other)))
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "benchmark", "run", "run"])

    def test_checkout_uses_caller_python_and_bypasses_installed_copy(self):
        self.checkout()
        shims = self.home / ".asdf/shims"
        shims.mkdir(parents=True)
        self.env["ASDF_DATA_DIR"] = shell_path(shims.parent)
        wrong_python = shims / "python3"
        wrong_python.write_bytes(b"#!/bin/sh\nexit 41\n")
        wrong_python.chmod(0o700)
        self.command.write_bytes(b"#!/bin/sh\nexit 42\n")
        self.assertIn("SMoA source:", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run"])

    def test_configured_checkout_does_not_require_installed_launcher(self):
        self.checkout()
        self.command.unlink()
        self.launch()
        self.assertEqual(self.calls(), ["benchmark", "run"])

    def test_checkout_without_config_discovers_without_installing(self):
        self.checkout()
        self.config.unlink()
        self.command.write_bytes(b"#!/bin/sh\nexit 42\n")
        self.launch()
        self.assertEqual(self.calls(), ["discover", "benchmark", "run"])

    def test_checkout_falls_back_to_uv_when_python_is_unusable(self):
        active, python = self.checkout()
        managed_python = active / "managed-python"
        python.rename(managed_python)
        python.write_bytes(b"#!/bin/sh\nexit 1\n")
        python.chmod(0o700)
        uv = active / "uv"
        uv.write_bytes(b'''#!/bin/sh
set -eu
printf '%s\\n' "$*" >> "$HOME/uv-calls"
if [ "$1 $2" = 'python find' ]; then
    printf '%s\\n' "$SMOA_TEST_PYTHON"
fi
''')
        uv.chmod(0o700)
        self.env["SMOA_TEST_PYTHON"] = shell_path(managed_python)
        self.launch()
        self.assertEqual((self.home / "uv-calls").read_text().splitlines(),
                         ["python install 3.14", "python find 3.14"])
        self.assertEqual(self.calls(), ["benchmark", "run"])

    def test_rediscovery_preserves_original_and_has_its_own_selection(self):
        self.launch()
        before = self.config.read_bytes()
        marker = Path(str(self.config) + ".launcher-selected")
        selection = marker.read_bytes()
        stdout = self.launch("--rediscover")
        self.assertIn("Rediscovering", stdout)
        self.assertIn("Reuse this configuration: zsh ", stdout)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(marker.read_bytes(), selection)
        discoveries = list(self.config.parent.glob("rediscovery.*/mac.json"))
        self.assertEqual(len(discoveries), 1)
        self.assertTrue(Path(str(discoveries[0]) + ".launcher-selected").is_file())
        self.assertEqual(self.calls(), ["benchmark", "run", "discover", "benchmark", "run"])

    def test_cancelled_rediscovery_does_not_start_calibration(self):
        (self.home / "cancel-discovery").touch()
        self.launch("--rediscover")
        self.assertEqual(self.calls(), ["discover"])

    def test_incomplete_first_checkout_keeps_discovery_code_and_skips_benchmark(self):
        self.checkout()
        self.config.unlink()
        (self.home / "incomplete-discovery").touch()
        stdout = self.launch()
        self.assertIn("The new draft is still incomplete", stdout)
        self.assertEqual([line for line in stdout.splitlines() if "diagnostic code:" in line],
                         ["SMoA diagnostic code: 1008392832"])
        self.assertEqual(self.calls(), ["discover"])
        self.assertFalse(Path(str(self.config) + ".launcher-selected").exists())
        self.assertNotIn("Initial prompt", stdout)

    def test_incomplete_rediscovery_keeps_discovery_code_and_skips_benchmark(self):
        original = self.config.read_bytes()
        (self.home / "incomplete-discovery").touch()
        stdout = self.launch("--rediscover")
        self.assertIn("The new draft is still incomplete", stdout)
        self.assertEqual([line for line in stdout.splitlines() if "diagnostic code:" in line],
                         ["SMoA diagnostic code: 1008392832"])
        self.assertEqual(self.calls(), ["discover"])
        self.assertEqual(self.config.read_bytes(), original)
        self.assertNotIn("Initial prompt", stdout)

    def test_first_standalone_rediscovery_scans_once_without_installing(self):
        self.checkout()
        cache = self.home / ".cache/smoa/launcher-source"
        cache.mkdir(parents=True)
        self.script.with_name("smoa.py").rename(cache / "smoa.py")
        self.config.unlink()
        self.command.unlink()
        self.launch("--rediscover")
        self.assertFalse(self.config.exists())
        self.assertEqual(self.calls(), ["discover", "benchmark", "run"])

    def test_existing_draft_requires_confirmation_before_replacement(self):
        draft = '{"model": "CHANGE_MODEL"}\n'
        self.config.write_text(draft)
        stdout = self.launch(input_text="no\n")
        self.assertIn("Rediscover and replace this draft?", stdout)
        self.assertIn("SMoA diagnostic code: 1000032768", stdout)
        self.assertLess(stdout.index("SMoA diagnostic code:"), stdout.index("Rediscover and replace"))
        self.assertEqual(self.config.read_text(), draft)
        self.assertEqual(self.calls(), ["diagnose"])
        self.assertEqual(list(self.config.parent.glob("recovery.*")), [])

    def test_confirmed_draft_recovery_backs_up_and_keeps_custom_config_path(self):
        custom = self.home / "custom settings.json"
        draft = '{"model": "CHANGE_MODEL"}\n'
        custom.write_text(draft)
        report = custom.with_suffix(".discovery.json")
        report.write_text('{"old": true}\n')
        stdout = self.launch(shell_path(custom), input_text="yes\nFix the bug\n")
        self.assertIn("Previous configuration backed up in:", stdout)
        self.assertEqual(custom.read_text(), '{"cycles": 2}\n')
        self.assertEqual(report.read_text(), '{}\n')
        backups = list(self.home.glob("recovery.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "original-config.json").read_text(), draft)
        self.assertEqual((backups[0] / "original-discovery.json").read_text(), '{"old": true}\n')
        self.assertEqual((self.home / "benchmark-config").read_text().strip(), shell_path(custom))
        self.assertEqual((self.home / "diagnosed-config").read_text().strip(), shell_path(custom))
        self.assertTrue(Path(str(custom) + ".launcher-selected").is_file())
        self.assertEqual(self.calls(), ["diagnose", "discover", "benchmark", "run"])

    def test_cancelled_or_failed_draft_recovery_preserves_config_and_report(self):
        draft = '{"model": "CHANGE_MODEL"}\n'
        report = self.config.with_suffix(".discovery.json")
        self.config.write_text(draft)
        report.write_text('{"old": true}\n')
        for marker, success in (("cancel-discovery", True), ("fail-discovery", False)):
            with self.subTest(marker=marker):
                flag = self.home / marker
                flag.touch()
                self.launch(input_text="yes\n", success=success)
                flag.unlink()
                self.assertEqual(self.config.read_text(), draft)
                self.assertEqual(report.read_text(), '{"old": true}\n')
                self.assertFalse(Path(str(self.config) + ".launcher-selected").exists())
        self.assertEqual(self.calls(), ["diagnose", "discover", "diagnose", "discover"])

    def test_still_incomplete_recovery_offers_setup_again_next_launch(self):
        self.config.write_text('{"model": "CHANGE_OLD"}\n')
        (self.home / "incomplete-discovery").touch()
        stdout = self.launch(input_text="yes\n")
        self.assertIn("The new draft is still incomplete", stdout)
        self.assertEqual(self.calls(), ["diagnose", "discover"])
        self.assertIn("CHANGE_MODEL", self.config.read_text())
        stdout = self.launch(input_text="\n")
        self.assertIn("Rediscover and replace this draft?", stdout)
        self.assertEqual(self.calls(), ["diagnose", "discover", "diagnose"])

    def test_older_cli_without_diagnose_still_allows_recovery(self):
        self.config.write_text('{"model": "CHANGE_OLD"}\n')
        (self.home / "fail-diagnose").touch()
        stdout = self.launch(input_text="yes\nFix the bug\n")
        self.assertIn("Previous configuration backed up in:", stdout)
        self.assertEqual(self.config.read_text(), '{"cycles": 2}\n')
        self.assertEqual(self.calls(), ["diagnose", "discover", "benchmark", "run"])


if __name__ == "__main__":
    unittest.main()
