"""Launcher handoff and resume with fake commands, without downloads/inference.

Host/TTY guards are bypassed only in the temporary script. Prefer zsh; bash
also exercises the shared shell syntax on hosts where zsh is unavailable.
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


def native_path(value):
    if os.name == "nt" and value.startswith("/tmp/"):
        return Path(tempfile.gettempdir()) / value[len("/tmp/"):]
    return Path(value[1] + ":" + value[2:]) if os.name == "nt" else Path(value)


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
        self.script = root / "launcher with spaces.sh"
        source = Path(__file__).with_name("smoa.zsh").read_text(encoding="utf-8")
        source = source.replace("[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]]", "true")
        source = source.replace("[[ -t 0 && -t 1 ]]", "true")
        self.script.write_bytes(source.encode("utf-8"))
        self.command = self.home / ".local/bin/smoa"
        self.command.parent.mkdir(parents=True)
        self.command.write_bytes(b'''#!/bin/sh
set -eu
if [ "$1" = --help ]; then
    printf 'launcher-check setup-prompt credentials credential-probe benchmark run\\n'
    exit 0
fi
if [ "$1" = launcher-check ] && [ "${2:-}" = --help ]; then
    printf '%s\\n' '--html --details --inventory --json --quiet'
    exit 0
fi
if [ "$1" = credentials ] && [ "${2:-}" = --help ]; then
    printf '%s\\n' '--all-supported --config --repo --set'
    exit 0
fi
if [ "$1" = launcher-check ] && [ "${2:-}" = --quiet ]; then
    printf 'launcher-check-selected\\n' >> "$HOME/calls"
else
    printf '%s\\n' "$1" >> "$HOME/calls"
fi
case "$1" in
credentials)
    shift
    [ "${1:-}" = --all-supported ] || exit 93
    printf '%s\\n' "$@" > "$HOME/credential-arguments"
    [ ! -f "$HOME/fail-credentials" ] || exit 5
    ;;
launcher-check)
    shift
    if [ "$1" = --quiet ]; then
        shift
        printf '%s\\n' "$@" > "$HOME/selected-check-arguments"
        [ ! -f "$HOME/invalid-selection" ] || exit 1
    else
        printf '%s\\n' "$1" > "$HOME/checked-config"
        printf '%s\\n' "$@" > "$HOME/card-arguments"
        [ ! -f "$HOME/fail-card-export" ] || exit 2
        if grep -q -e CHANGE_ -e broken "$1"; then
            printf 'Configuration needs repair.\\n'
            exit 1
        fi
        printf 'Machine / inference engines / models / suggested I-P-M roles\\n'
    fi
    ;;
setup-prompt)
    shift
    printf '%s\\n' "$@" > "$HOME/setup-arguments"
    [ ! -f "$HOME/fail-prompt" ] || exit 7
    printf 'BEGIN SMOA SETUP PROMPT\\nPrompt copied to clipboard.\\n'
    ;;
benchmark)
    printf '%s\\n' "$2" > "$HOME/benchmark-config"
    [ ! -f "$HOME/fail-benchmark" ] || exit 7
    mkdir -p "$4"
    [ ! -f "$HOME/unconfirmed" ] || exit 0
    cp "$2" "$4/selected-config.json"
    ;;
run)
    [ "$3" = --prompt-file ] && [ "$4" = - ]
    cat > "$HOME/received-prompt"
    ;;
*) exit 92 ;;
esac
''')
        self.command.chmod(0o700)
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

    def launch(self, *args, success=True, input_text="Fix the bug\n", cwd=None):
        result = subprocess.run([SHELL, shell_path(self.script), *args],
                                input=input_text.encode("utf-8"), capture_output=True,
                                env=self.env, cwd=cwd, timeout=15)
        # Feed LF on Windows too, avoiding a trailing CR in the shell's answer.
        stdout = result.stdout.decode("utf-8")
        stderr = result.stderr.decode("utf-8")
        self.last_stderr = stderr
        if success:
            self.assertEqual(result.returncode, 0, stdout + stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return stdout

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def setup_args(self):
        return (self.home / "setup-arguments").read_text().splitlines()

    def assert_handoff(self, stdout):
        self.assertEqual(stdout.count("[y/N] >"), 1)
        self.assertEqual(stdout.count("BEGIN SMOA SETUP PROMPT"), 1)
        self.assertNotIn("Initial prompt >", stdout)
        self.assertNotIn("support", stdout)
        self.assertNotIn("benchmark", self.calls())
        self.assertNotIn("run", self.calls())

    def test_missing_config_acceptance_hands_off_without_creating_config(self):
        self.config.unlink()
        stdout = self.launch(input_text="yes\n")
        self.assert_handoff(stdout)
        self.assertEqual(self.calls(), ["credentials", "setup-prompt"])
        self.assertFalse(self.config.exists())
        self.assertFalse(self.config.with_suffix(".discovery.json").exists())
        self.assertEqual(self.setup_args(), ["--out", shell_path(self.config),
                         "--repo", shell_path(Path.cwd()), "--launcher", shell_path(self.script)])

    def test_missing_config_decline_or_eof_stops_before_bootstrap(self):
        self.config.unlink()
        self.command.unlink()
        for answer in ("no\n", "\n", "", "unexpected\n"):
            with self.subTest(answer=answer):
                stdout = self.launch(input_text=answer)
                self.assertEqual(self.calls(), [])
                self.assertEqual(stdout.count("[y/N] >"), 1)
                self.assertFalse((self.home / ".cache").exists())
                self.assertFalse(self.config.exists())

    def test_existing_scaffold_is_checked_then_handed_off_unchanged(self):
        draft = '{"_setup": {"schema": "smoa-scaffold-v1"}, "model": "CHANGE_MODEL"}'
        self.config.write_text(draft)
        stdout = self.launch(input_text="sì\n")
        self.assert_handoff(stdout)
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "setup-prompt"])
        self.assertEqual(self.config.read_text(), draft)
        self.assertLess(stdout.index("Configuration needs repair"), stdout.index("[y/N] >"))

    def test_invalid_configuration_can_decline_without_a_prompt_or_changes(self):
        self.config.write_text('{broken JSON')
        report = self.config.with_suffix(".discovery.json")
        report.write_text('{"old": true}')
        stdout = self.launch(input_text="no\n")
        self.assertEqual(self.calls(), ["credentials", "launcher-check"])
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", stdout)
        self.assertEqual(self.config.read_text(), '{broken JSON')
        self.assertEqual(report.read_text(), '{"old": true}')
        self.assertFalse((self.home / ".local/share/smoa/launcher-runs").exists())

    def test_launcher_requests_an_adjacent_html_card_without_opening_a_browser(self):
        self.launch()
        self.assertEqual((self.home / "card-arguments").read_text().splitlines(),
                         [shell_path(self.config), "--html", shell_path(self.config) + ".card.html"])

    def test_credentials_receive_exact_config_and_repository_before_validation(self):
        project = self.home / "project with spaces"
        project.mkdir()
        target = project / "custom config.json"
        target.write_text('{}\n')
        self.launch("custom config.json", cwd=project)
        args = (self.home / "credential-arguments").read_text().splitlines()
        self.assertEqual(args[0], "--all-supported")
        self.assertEqual(args[1::2], ["--config", "--repo"])
        self.assertEqual(native_path(args[2]), target)
        self.assertEqual(native_path(args[4]), project)
        self.assertEqual(self.calls()[:2], ["credentials", "launcher-check"])

    def test_failed_credentials_stop_before_handoff_validation_or_inference(self):
        (self.home / "fail-credentials").touch()
        for state in ("valid", "invalid", "missing"):
            with self.subTest(state=state):
                self.log.unlink(missing_ok=True)
                if state == "missing":
                    self.config.unlink()
                else:
                    self.config.write_text('{}' if state == "valid" else '{broken JSON')
                before = self.config.read_bytes() if self.config.exists() else None
                output = self.launch(input_text="yes\n", success=False)
                self.assertEqual(self.calls(), ["credentials"])
                self.assertNotIn("BEGIN SMOA SETUP PROMPT", output)
                self.assertNotIn("Initial prompt", output)
                self.assertFalse((self.home / ".local/share/smoa/launcher-runs").exists())
                self.assertEqual(self.config.read_bytes() if self.config.exists() else None, before)

    def test_card_export_failure_does_not_trigger_a_setup_interview_or_inference(self):
        (self.home / "fail-card-export").touch()
        output = self.launch(success=False)
        self.assertEqual(self.calls(), ["credentials", "launcher-check"])
        self.assertNotIn("[y/N]", output)
        self.assertNotIn("Initial prompt", output)

    def test_repeat_unfinished_setup_offers_one_handoff_each_time(self):
        self.config.write_text('{"model": "CHANGE_MODEL"}')
        self.assert_handoff(self.launch(input_text="yes\n"))
        self.assert_handoff(self.launch(input_text="yes\n"))
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "setup-prompt"] * 2)

    def test_rerun_after_assistant_finishes_validates_then_shows_card_and_runs(self):
        self.config.unlink()
        self.assert_handoff(self.launch(input_text="yes\n"))
        self.config.write_text('{"cycles": 2}\n')
        stdout = self.launch()
        self.assertEqual(self.calls(), ["credentials", "setup-prompt", "credentials", "launcher-check", "benchmark", "run"])
        self.assertIn("suggested I-P-M roles", stdout)
        self.assertNotIn("[y/N] >", stdout)
        self.assertLess(stdout.index("suggested I-P-M roles"), stdout.index("Initial prompt >"))

    def test_explicit_missing_relative_path_preserves_original_working_directory(self):
        project = self.home / "project with spaces"
        project.mkdir()
        target = project / "new folder/custom config.json"
        stdout = self.launch("new folder/custom config.json", cwd=project, input_text="yes\n")
        self.assert_handoff(stdout)
        args = self.setup_args()
        self.assertEqual(args[::2], ["--out", "--repo", "--launcher"])
        self.assertEqual(native_path(args[1]), target)
        self.assertEqual(native_path(args[3]), project)
        self.assertEqual(native_path(args[5]), self.script)
        self.assertFalse(target.parent.exists())

    def test_first_launch_then_reuse_validates_source_and_saved_selection(self):
        self.assertIn("first launch", self.launch())
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run",
                                      "credentials", "launcher-check", "launcher-check-selected", "run"])
        self.assertEqual((self.home / "received-prompt").read_text(), "Fix the bug\n")
        selected = Path(str(self.config) + ".launcher-selected").read_text().strip()
        self.assertEqual((self.home / "selected-check-arguments").read_text().splitlines(),
                         [selected, "--report-for", shell_path(self.config)])

    def test_changed_config_and_explicit_recalibration(self):
        self.launch()
        self.config.write_text('{"cycles": 3}\n')
        self.assertIn("configuration changed", self.launch())
        self.assertIn("recalibration requested", self.launch("--recalibrate"))
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"] * 3)

    def test_missing_selected_file_restarts_setup(self):
        self.launch()
        selected = Path(str(self.config) + ".launcher-selected").read_text().strip()
        native_path(selected).unlink()
        self.assertIn("saved setup missing", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"] * 2)

    def test_invalid_selected_file_does_not_run_without_recalibration(self):
        self.launch()
        (self.home / "invalid-selection").touch()
        self.assertIn("saved setup missing or invalid", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run",
                                      "credentials", "launcher-check", "launcher-check-selected", "benchmark", "run"])

    def test_unconfirmed_setup_is_not_saved(self):
        (self.home / "unconfirmed").touch()
        self.launch(success=False)
        self.assertFalse(Path(str(self.config) + ".launcher-selected").exists())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark"])

    def test_failed_recalibration_preserves_previous_selection(self):
        self.launch()
        marker = Path(str(self.config) + ".launcher-selected")
        before = marker.read_bytes()
        (self.home / "fail-benchmark").touch()
        self.launch("--recalibrate", success=False)
        self.assertEqual(marker.read_bytes(), before)
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run", "credentials", "launcher-check", "benchmark",
                                      "credentials", "launcher-check", "launcher-check-selected", "run"])

    def test_custom_configuration_has_separate_selection(self):
        self.launch()
        other = self.home / "other config.json"
        other.write_text('{}\n')
        self.assertIn("first launch", self.launch(shell_path(other)))
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"] * 2 +
                         ["credentials", "launcher-check", "launcher-check-selected", "run"])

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
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_installed_runtime_path_is_visible(self):
        output = self.launch()
        self.assertIn("SMoA runtime: " + shell_path(self.command), output)

    def test_configured_checkout_does_not_require_installed_launcher(self):
        self.checkout()
        self.command.unlink()
        self.launch()
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_checkout_missing_config_hands_off_without_install_or_discovery(self):
        self.checkout()
        self.config.unlink()
        self.command.write_bytes(b"#!/bin/sh\nexit 42\n")
        self.assert_handoff(self.launch(input_text="yes\n"))
        self.assertEqual(self.calls(), ["credentials", "setup-prompt"])
        self.assertFalse(self.config.exists())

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
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_rediscovery_hands_off_same_target_and_preserves_selection(self):
        self.launch()
        before = self.config.read_bytes()
        marker = Path(str(self.config) + ".launcher-selected")
        selection = marker.read_bytes()
        stdout = self.launch("--rediscover", input_text="yes\n")
        self.assertEqual(stdout.count("[y/N] >"), 1)
        self.assertIn("BEGIN SMOA SETUP PROMPT", stdout)
        self.assertNotIn("Initial prompt >", stdout)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(marker.read_bytes(), selection)
        self.assertEqual(self.setup_args()[1], shell_path(self.config))
        self.assertEqual(list(self.config.parent.glob("rediscovery.*")), [])
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run", "credentials", "setup-prompt"])

    def test_declined_rediscovery_is_immediate(self):
        self.command.unlink()
        before = self.config.read_bytes()
        self.launch("--rediscover", input_text="no\n")
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.home / ".cache").exists())

    def test_standalone_uses_current_cache_when_install_is_older(self):
        self.checkout()
        cache = self.home / ".cache/smoa/launcher-source-v3"
        cache.mkdir(parents=True)
        self.script.with_name("smoa.py").rename(cache / "smoa.py")
        self.command.write_bytes(b"#!/bin/sh\nprintf 'old CLI help\\n'\n")
        self.config.unlink()
        self.assert_handoff(self.launch(input_text="yes\n"))
        self.assertEqual(self.calls(), ["credentials", "setup-prompt"])
        self.assertEqual(self.setup_args()[-1], shell_path(self.script))
        self.assertFalse(self.config.exists())

    def test_stale_cache_fails_without_legacy_discovery(self):
        self.checkout()
        self.script.with_name("smoa.py").unlink()
        cache = self.home / ".cache/smoa/launcher-source-v3"
        cache.mkdir(parents=True)
        (cache / "smoa.py").write_bytes(b"#!/bin/sh\nprintf 'old CLI help\\n'\n")
        self.command.unlink()
        stdout = self.launch("--rediscover", input_text="yes\n", success=False)
        self.assertEqual(self.calls(), [])
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", stdout)

    def test_checkout_requires_both_credential_capabilities(self):
        self.checkout()
        source = self.script.with_name("smoa.py")
        current = source.read_bytes()
        for missing in (b" credentials", b" credential-probe"):
            with self.subTest(missing=missing):
                source.write_bytes(current.replace(missing, b"", 1))
                self.launch(success=False)
                self.assertEqual(self.calls(), [])

    def test_checkout_requires_all_supported_credential_policy(self):
        self.checkout()
        source = self.script.with_name("smoa.py")
        source.write_bytes(source.read_bytes().replace(b"--all-supported", b"--selected-only", 1))
        self.launch(success=False)
        self.assertIn("all-services credential setup (--all-supported)", self.last_stderr)
        self.assertEqual(self.calls(), [])

    def test_installed_copy_with_old_credential_policy_uses_current_source(self):
        self.checkout()
        cache = self.home / ".cache/smoa/launcher-source-v3"
        cache.mkdir(parents=True)
        self.script.with_name("smoa.py").rename(cache / "smoa.py")
        self.command.write_bytes(self.command.read_bytes().replace(b"--all-supported", b"--selected-only", 1))
        output = self.launch()
        self.assertIn("SMoA source: " + shell_path(cache), output)
        self.assertNotIn("SMoA runtime:", output)
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_old_v2_cache_is_preserved_when_fresh_v3_is_created(self):
        active, _ = self.checkout()
        fresh = self.home / "current source.py"
        self.script.with_name("smoa.py").rename(fresh)
        old_cache = self.home / ".cache/smoa/launcher-source-v2"
        old_cache.mkdir(parents=True)
        old_source = old_cache / "smoa.py"
        old_bytes = self.command.read_bytes().replace(b"--all-supported", b"--selected-only", 1)
        old_source.write_bytes(old_bytes)
        (old_cache / "local-user-change").write_text("preserve this cache")
        self.command.write_bytes(old_bytes)
        git = active / "git"
        git.write_bytes(b'''#!/bin/sh
set -eu
if [ "$1" = --version ]; then
    printf 'git version fixture\\n'
    exit 0
fi
[ "$1" = clone ] && [ "$2" = --depth ] && [ "$3" = 1 ]
printf '%s\\n' "$@" > "$HOME/clone-arguments"
mkdir -p "$5"
cp "$SMOA_TEST_SOURCE" "$5/smoa.py"
''')
        git.chmod(0o700)
        self.env["SMOA_TEST_SOURCE"] = shell_path(fresh)
        self.env["SMOA_TEST_GIT"] = shell_path(git)
        # Git for Windows can prioritize its native git.exe over a PATH-only
        # shell fixture. Bind this test's git command explicitly: no download.
        self.script.write_bytes(self.script.read_bytes().replace(
            b"set -eu\n", b'set -eu\ngit() { "$SMOA_TEST_GIT" "$@"; }\n', 1))
        output = self.launch()
        current_cache = self.home / ".cache/smoa/launcher-source-v3"
        self.assertIn("SMoA source: " + shell_path(current_cache), output)
        self.assertEqual((self.home / "clone-arguments").read_text().splitlines(),
                         ["clone", "--depth", "1", "https://github.com/chirale/smoa.git", shell_path(current_cache)])
        self.assertEqual(old_source.read_bytes(), old_bytes)
        self.assertEqual((old_cache / "local-user-change").read_text(), "preserve this cache")
        self.assertEqual((current_cache / "smoa.py").read_bytes(), fresh.read_bytes())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_installed_copy_without_credentials_uses_current_cached_source(self):
        self.checkout()
        cache = self.home / ".cache/smoa/launcher-source-v3"
        cache.mkdir(parents=True)
        self.script.with_name("smoa.py").rename(cache / "smoa.py")
        self.command.write_bytes(self.command.read_bytes().replace(b" credentials", b"", 1))
        self.assertIn("SMoA source:", self.launch())
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "benchmark", "run"])

    def test_prompt_generation_failure_never_changes_existing_config(self):
        self.config.write_text('{"model": "CHANGE_OLD"}')
        (self.home / "fail-prompt").touch()
        self.launch(input_text="yes\n", success=False)
        self.assertEqual(self.calls(), ["credentials", "launcher-check", "setup-prompt"])
        self.assertEqual(self.config.read_text(), '{"model": "CHANGE_OLD"}')


if __name__ == "__main__":
    unittest.main()
